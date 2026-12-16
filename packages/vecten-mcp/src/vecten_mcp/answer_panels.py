"""Answer panels (MCP Apps): when a tool call gets them, and the structured body they read."""

import json
from collections.abc import Mapping
from importlib.resources import files

from mcp.server.mcpserver.resources import TextResource
from mcp.types import CallToolResult, ClientCapabilities, TextContent, Tool

from vecten_mcp.admin_service import SETTINGS
from vecten_mcp.auth.service import SESSION_SECONDS

UI_EXTENSION = "io.modelcontextprotocol/ui"
STRUCTURED_TOOLS = frozenset({"query_metrics", "sql-exec"})
PANEL_MIME_TYPE = "text/html;profile=mcp-app"
ANSWER_CARD_URI = "ui://vecten/answer-card"
# The panel is one self-contained document: it may reach no origin at all.
NO_ORIGINS_CSP = {
    "connectDomains": [],
    "resourceDomains": [],
    "frameDomains": [],
    "baseUriDomains": [],
}
PANEL_FILES: Mapping[str, str] = {ANSWER_CARD_URI: "assets/panels/answer-card.html"}
TOOL_PANELS: Mapping[str, str] = {"query_metrics": ANSWER_CARD_URI, "sql-exec": ANSWER_CARD_URI}
# Declarations a client made at initialize, by signed-in session (principal, client, session).
UI_SESSIONS = "ui_sessions"
# Tools only a panel calls; a client that cannot render panels would show them to the model.
APP_ONLY_TOOLS = frozenset({"answer_card_query"})


def apps_enabled(state) -> bool:
    """Whether an admin has turned answer panels on."""
    stored = state.get("settings", "mcp_apps") or {"value": SETTINGS["mcp_apps"]["default"]}
    return stored["value"] is True


def declares_ui(capabilities: ClientCapabilities | None) -> bool:
    """Whether the request's client declared the MCP Apps extension."""
    return capabilities is not None and UI_EXTENSION in (capabilities.extensions or {})


def with_structured_body(result: CallToolResult) -> CallToolResult:
    """Add the tool's text body as structured content, leaving the text the model reads as is.

    The body is parsed from the text block itself, so the panel and the model read one
    document. Error text that is not a JSON object becomes `{"error": text}`.
    """
    if not result.content or not isinstance(result.content[0], TextContent):
        return result
    text = result.content[0].text
    try:
        body = json.loads(text)
    except ValueError:
        body = None
    if not isinstance(body, dict):
        if not result.is_error:
            return result
        body = {"error": text}
    return result.model_copy(update={"structured_content": body})


def shipped_panel(uri: str) -> str:
    """The panel document shipped in the wheel for a `ui://` URI."""
    return files("vecten_mcp").joinpath(PANEL_FILES[uri]).read_text(encoding="utf-8")


def check_declared_panels(tool_panels: Mapping[str, str]) -> None:
    """Refuse to start when a tool points at a panel the wheel does not ship."""
    for tool, uri in tool_panels.items():
        if uri not in PANEL_FILES or not files("vecten_mcp").joinpath(PANEL_FILES[uri]).is_file():
            raise RuntimeError(f"tool {tool} declares panel {uri}, which is not shipped")


def panel_resources() -> list[TextResource]:
    """Every shipped panel as a resource, with the content security policy the host enforces."""
    return [
        TextResource(
            uri=uri,
            name=uri.removeprefix("ui://"),
            mime_type=PANEL_MIME_TYPE,
            meta={"ui": {"csp": NO_ORIGINS_CSP}},
            text=shipped_panel(uri),
        )
        for uri in PANEL_FILES
    ]


def visible_panels(allowed_tools: Mapping[str, object]) -> frozenset[str]:
    """The panel URIs a principal may list and read: those of the tools it may call."""
    return frozenset(uri for tool, uri in TOOL_PANELS.items() if tool in allowed_tools)


def with_panel(tool: Tool) -> Tool:
    """The tool as listed: pointing at its panel, and app-only when only panels call it."""
    ui: dict[str, object] = {}
    if tool.name in TOOL_PANELS:
        ui["resourceUri"] = TOOL_PANELS[tool.name]
    if tool.name in APP_ONLY_TOOLS:
        ui["visibility"] = ["app"]
    if not ui:
        return tool
    meta = dict(tool.meta or {})
    meta["ui"] = {**meta.get("ui", {}), **ui}
    return tool.model_copy(update={"meta": meta})


def initialize_declares_ui(params: Mapping[str, object] | None) -> bool:
    """Whether an `initialize` request's capabilities declare the MCP Apps extension."""
    capabilities = (params or {}).get("capabilities")
    extensions = capabilities.get("extensions") if isinstance(capabilities, dict) else None
    return isinstance(extensions, dict) and UI_EXTENSION in extensions


def session_key(resolved) -> str:
    return json.dumps([resolved.principal["id"], resolved.client_id, resolved.session_id])


def remember_declaration(state, resolved, declared: bool, now: float) -> None:
    """Record what a session declared at initialize; a later initialize replaces it."""
    state.put(
        UI_SESSIONS, session_key(resolved), {"declared": declared}, expires_at=now + SESSION_SECONDS
    )


def session_declared_ui(state, resolved, now: float) -> bool:
    """Whether the caller's signed-in session declared the MCP Apps extension at initialize."""
    row = state.get(UI_SESSIONS, session_key(resolved), now=now)
    return bool(row) and row.get("declared") is True
