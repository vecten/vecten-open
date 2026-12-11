"""SDK transport with authorization repeated at both discovery and invocation."""

import asyncio
import logging
from contextvars import ContextVar
from urllib.parse import urlparse

from mcp.server import MCPServer
from mcp.server.auth.middleware.auth_context import get_access_token
from mcp.server.auth.provider import AccessToken
from mcp.server.auth.settings import AuthSettings
from mcp.server.mcpserver.exceptions import (
    ResourceNotFoundError,
    ToolError,
    UnexpectedToolError,
)
from mcp.server.transport_security import TransportSecuritySettings
from mcp.types import CallToolResult, TextContent

from vecten_mcp import __version__
from vecten_mcp.answer_panels import (
    STRUCTURED_TOOLS,
    TOOL_PANELS,
    apps_enabled,
    check_declared_panels,
    declares_ui,
    panel_resources,
    visible_panels,
    with_panel,
    with_structured_body,
)
from vecten_mcp.audit_call import AuditCall, current_audit
from vecten_mcp.auth.service import Resolved, is_admin
from vecten_mcp.extensions import tool_metadata
from vecten_mcp.failures import describe_error, sign_in_reason, warehouse_reason
from vecten_mcp.runtime import Runtime

current_request: ContextVar[tuple[Runtime, Resolved] | None] = ContextVar(
    "vecten_request", default=None
)
logger = logging.getLogger(__name__)


class Verifier:
    def __init__(self, runtime):
        self.runtime = runtime

    async def verify_token(self, token):
        try:
            resolved = self.runtime.oauth.resolve(token)
            return AccessToken(
                token=token,
                client_id=resolved.client_id,
                scopes=["mcp"],
                expires_at=int(resolved.expires_at),
                resource=self.runtime.oauth.resource,
                subject=resolved.principal["id"],
            )
        except ValueError:
            return None


class AuthorizedMCP(MCPServer):
    def __init__(self, runtime):
        self.runtime = runtime
        super().__init__(
            "Vecten",
            version=__version__,
            token_verifier=Verifier(runtime),
            auth=AuthSettings(
                issuer_url=runtime.oauth.issuer,
                resource_server_url=runtime.oauth.resource,
                validate_token_resource=True,
                required_scopes=["mcp"],
            ),
        )
        for name, tool in runtime.extensions.tools.items():
            metadata = tool_metadata(name, tool)
            self.add_tool(
                tool["handler"],
                name=name,
                title=metadata.title,
                description=metadata.description,
                annotations=metadata.annotations,
            )
        check_declared_panels(TOOL_PANELS)
        for resource in panel_resources():
            self.add_resource(resource)

    def resolved(self):
        access = get_access_token()
        if access is None:
            raise ValueError("authentication required")
        return self.runtime.oauth.resolve(access.token)

    def allowed_tools(self, resolved):
        allowed = self.runtime.extensions.tools_for(
            resolved.groups,
            admin=is_admin(resolved),
        )
        apps = getattr(self.runtime, "apps", None)
        if apps is not None and apps.scope(resolved.principal["id"]) is not None:
            from vecten_mcp.tools import APP_HANDLERS

            allowed = {
                name: handler
                for name, handler in allowed.items()
                if APP_HANDLERS.get(name) is handler
            }
        return allowed

    async def list_tools(self):
        resolved = self.resolved()
        allowed = self.allowed_tools(resolved)
        tools = [tool for tool in await super().list_tools() if tool.name in allowed]
        if await asyncio.to_thread(apps_enabled, self.runtime.state):
            return [with_panel(tool) for tool in tools]
        return tools

    async def panels_for_caller(self):
        if not await asyncio.to_thread(apps_enabled, self.runtime.state):
            return frozenset()
        return visible_panels(self.allowed_tools(self.resolved()))

    async def list_resources(self):
        visible = await self.panels_for_caller()
        return [r for r in await super().list_resources() if str(r.uri) in visible]

    async def read_resource(self, uri, context=None):
        # A panel the caller may not see reads exactly like one that does not exist.
        if str(uri) not in await self.panels_for_caller():
            raise ResourceNotFoundError(f"Unknown resource: {uri}")
        return await super().read_resource(uri, context)

    async def call_tool(self, name, arguments, context=None):
        result = await self.answer(name, arguments, context)
        capabilities = context.client_capabilities if context is not None else None
        if (
            name in STRUCTURED_TOOLS
            and isinstance(result, CallToolResult)
            and declares_ui(capabilities)
            and await asyncio.to_thread(apps_enabled, self.runtime.state)
        ):
            return with_structured_body(result)
        return result

    async def answer(self, name, arguments, context):
        resolved = self.resolved()
        call = AuditCall(self.runtime, resolved, name, arguments) if self.runtime.audit else None
        token = current_request.set((self.runtime, resolved))
        audit_token = current_audit.set(call)
        result, error = None, None
        try:
            if call:
                call.prepare(await asyncio.to_thread(call.policy, self.runtime))
            if name not in self.allowed_tools(resolved):
                if call:
                    call.refuse("tool_not_available")
                result = CallToolResult(
                    content=[
                        TextContent(
                            type="text",
                            text="Tool not available for your groups. "
                            "Use vecten user and vecten grant for administration.",
                        )
                    ],
                    is_error=True,
                )
            else:
                result = await super().call_tool(name, arguments, context)
            # A request for client input is not the call's result, so notices wait for one.
            if self.runtime.feedback_resolution and isinstance(result, CallToolResult):
                try:
                    notices = await asyncio.to_thread(
                        self.runtime.feedback_resolution.notices, resolved
                    )
                except Exception as exc:
                    logger.error("MCP definition notice failed: %s", describe_error(exc))
                    notices = []
                if notices:
                    result.meta = {**(result.meta or {}), "vecten/definition_changes": notices}
                    result.content.append(
                        TextContent(
                            type="text",
                            text="Definitions you reported have changed: "
                            + "; ".join(", ".join(n["definitions"]) or n["gap"] for n in notices),
                        )
                    )
            return result
        except asyncio.CancelledError as exc:
            error = exc
            raise
        except Exception as exc:
            error = exc
            receipt = call.receipt["id"] if call else None
            if isinstance(exc, ToolError) and not isinstance(exc, UnexpectedToolError):
                # Failed argument validation and failures a tool anticipated are text for the
                # caller; the log keeps only the class, since the arguments are the caller's.
                cause = type(exc.__cause__ or exc).__name__
                logger.info("MCP tool %s refused, receipt %s (%s)", name, receipt, cause)
                text = str(exc)
            else:
                logger.error(
                    "MCP tool %s failed, receipt %s: %s", name, receipt, describe_error(exc)
                )
                text = warehouse_reason(exc) or sign_in_reason(exc) or "Tool execution failed"
            result = CallToolResult(content=[TextContent(type="text", text=text)], is_error=True)
            return result
        finally:
            try:
                if call:
                    call.finish(result, error)
            finally:
                current_audit.reset(audit_token)
                current_request.reset(token)


def transport_app(runtime):
    server = AuthorizedMCP(runtime)
    hostname = urlparse(runtime.oauth.issuer).netloc
    app = server.streamable_http_app(
        streamable_http_path="/mcp",
        json_response=True,
        stateless_http=True,
        max_request_body_size=65536,
        transport_security=TransportSecuritySettings(
            allowed_hosts=[hostname], allowed_origins=[runtime.oauth.issuer]
        ),
    )
    return server, app
