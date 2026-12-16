"""SDK transport with authorization repeated at both discovery and invocation."""

import asyncio
import logging
import time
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
from mcp.types import CallToolResult, ClientCapabilities, TextContent

from vecten_mcp import __version__
from vecten_mcp.answer_panels import (
    APP_ONLY_TOOLS,
    STRUCTURED_TOOLS,
    TOOL_PANELS,
    apps_enabled,
    check_declared_panels,
    declares_ui,
    initialize_declares_ui,
    panel_resources,
    remember_declaration,
    session_declared_ui,
    visible_panels,
    with_panel,
    with_structured_body,
)
from vecten_mcp.audit_call import AuditCall, current_audit
from vecten_mcp.auth.service import Resolved, is_admin
from vecten_mcp.extensions import tool_metadata
from vecten_mcp.failures import describe_error, sign_in_reason, warehouse_reason
from vecten_mcp.runtime import Runtime
from vecten_mcp.server_instructions import (
    ALWAYS_LOAD_META,
    ALWAYS_LOADED_TOOLS,
    SERVER_INSTRUCTIONS,
)

current_request: ContextVar[tuple[Runtime, Resolved] | None] = ContextVar(
    "vecten_request", default=None
)
listing_capabilities: ContextVar[ClientCapabilities | None] = ContextVar(
    "vecten_listing_capabilities", default=None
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
            instructions=SERVER_INSTRUCTIONS,
            middleware=[self.remember_initialize],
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
                meta=dict(ALWAYS_LOAD_META) if name in ALWAYS_LOADED_TOOLS else None,
            )
        check_declared_panels(TOOL_PANELS)
        for resource in panel_resources():
            self.add_resource(resource)

    def resolved(self):
        access = get_access_token()
        if access is None:
            raise ValueError("authentication required")
        return self.runtime.oauth.resolve(access.token)

    def allowed_tools(self, resolved, *, app_client=False):
        allowed = self.runtime.extensions.tools_for(
            resolved.groups,
            admin=is_admin(resolved),
        )
        if not app_client:
            allowed = {name: h for name, h in allowed.items() if name not in APP_ONLY_TOOLS}
        apps = getattr(self.runtime, "apps", None)
        if apps is not None and apps.scope(resolved.principal["id"]) is not None:
            from vecten_mcp.tools import APP_HANDLERS

            allowed = {
                name: handler
                for name, handler in allowed.items()
                if APP_HANDLERS.get(name) is handler
            }
        return allowed

    async def _handle_list_tools(self, ctx, params):
        # The SDK drops the request context before list_tools; which tools are listed
        # depends on the capabilities this request declares (mcp>=2.3,<2.4).
        token = listing_capabilities.set(ctx.session.client_capabilities)
        try:
            return await super()._handle_list_tools(ctx, params)
        finally:
            listing_capabilities.reset(token)

    async def remember_initialize(self, ctx, call_next):
        # The server is stateless, so a client on the older handshake declares its
        # capabilities once, here, and never again; its session keeps the declaration.
        if ctx.method == "initialize":
            access = get_access_token()
            if access is not None:
                resolved = self.runtime.oauth.resolve(access.token)
                declared = initialize_declares_ui(ctx.params)
                await asyncio.to_thread(
                    remember_declaration, self.runtime.state, resolved, declared, time.time()
                )
        return await call_next(ctx)

    async def app_client(self, capabilities):
        if not await asyncio.to_thread(apps_enabled, self.runtime.state):
            return False
        if declares_ui(capabilities):
            return True
        resolved = self.resolved()
        return await asyncio.to_thread(
            session_declared_ui, self.runtime.state, resolved, time.time()
        )

    async def list_tools(self):
        resolved = self.resolved()
        apps_on = await asyncio.to_thread(apps_enabled, self.runtime.state)
        app_client = await self.app_client(listing_capabilities.get())
        allowed = self.allowed_tools(resolved, app_client=app_client)
        tools = [tool for tool in await super().list_tools() if tool.name in allowed]
        if apps_on:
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
        capabilities = context.client_capabilities if context is not None else None
        app_client = await self.app_client(capabilities)
        result = await self.answer(name, arguments, context, app_client=app_client)
        if name in STRUCTURED_TOOLS | APP_ONLY_TOOLS and app_client:
            if isinstance(result, CallToolResult):
                return with_structured_body(result)
        return result

    async def answer(self, name, arguments, context, *, app_client):
        resolved = self.resolved()
        call = AuditCall(self.runtime, resolved, name, arguments) if self.runtime.audit else None
        token = current_request.set((self.runtime, resolved))
        audit_token = current_audit.set(call)
        result, error = None, None
        try:
            if call:
                call.prepare(await asyncio.to_thread(call.policy, self.runtime))
            if name not in self.allowed_tools(resolved, app_client=app_client):
                if call:
                    call.refuse("tool_not_available")
                panel_only = name in APP_ONLY_TOOLS and name in self.allowed_tools(
                    resolved, app_client=True
                )
                text = (
                    f"{name} is for answer panels, and answer panels are not available to this "
                    "client: it has not declared MCP Apps support, or mcp_apps is off."
                    if panel_only
                    else "Tool not available for your groups. "
                    "Use vecten user and vecten grant for administration."
                )
                result = CallToolResult(
                    content=[TextContent(type="text", text=text)], is_error=True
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
