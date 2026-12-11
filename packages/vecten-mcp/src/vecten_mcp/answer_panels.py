"""Answer panels (MCP Apps): when a tool call gets them, and the structured body they read."""

import json

from mcp.types import CallToolResult, ClientCapabilities, TextContent

from vecten_mcp.admin_service import SETTINGS

UI_EXTENSION = "io.modelcontextprotocol/ui"
STRUCTURED_TOOLS = frozenset({"query_metrics", "sql-exec"})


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
