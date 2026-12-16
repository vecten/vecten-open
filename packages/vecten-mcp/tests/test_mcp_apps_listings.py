"""What the authenticated MCP endpoint lists and serves for answer panels, for every pairing of
the `mcp_apps` setting with how a client declares the MCP Apps extension."""

import importlib.util
from pathlib import Path

import pytest


def helper(module, name):
    spec = importlib.util.spec_from_file_location(name, Path(__file__).with_name(module + ".py"))
    assert spec is not None and spec.loader is not None
    loaded = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(loaded)
    return loaded


service_fixture = helper("test_tool_service", "listings_service_fixture")
builtins = service_fixture.builtins
card = helper("test_answer_card_query", "listings_card_fixture")

PANEL = "ui://vecten/answer-card"
PANEL_MIME_TYPE = "text/html;profile=mcp-app"
CURRENT_PROTOCOL = "2026-07-28"

# How a client tells the server it renders MCP Apps: not at all, on every request (the current
# protocol), or once at initialize (the older handshake).
CLIENTS = ["undeclared", "per_request", "at_initialize"]


def request(builtins, client, method, params=None):
    """Send one request as the given kind of client and return the JSON-RPC reply as is."""
    handshake = client == "at_initialize"
    protocol = card.HANDSHAKE_PROTOCOL if handshake else CURRENT_PROTOCOL
    headers = {
        "Accept": "application/json, text/event-stream",
        "MCP-Protocol-Version": protocol,
        "Authorization": "Bearer " + builtins.token,
        "mcp-method": method,
    }
    if params and "uri" in params:
        headers["mcp-name"] = params["uri"]
    body = dict(params or {})
    if not handshake:
        declared = card.UI_CLIENT if client == "per_request" else {}
        body["_meta"] = {
            "io.modelcontextprotocol/protocolVersion": protocol,
            "io.modelcontextprotocol/clientCapabilities": declared,
        }
    message = {"jsonrpc": "2.0", "id": 1, "method": method, "params": body}
    return builtins.http.post("/mcp", headers=headers, json=message).json()


@pytest.mark.parametrize("on", [False, True], ids=["apps_off", "apps_on"])
@pytest.mark.parametrize("client", CLIENTS)
def test_what_each_client_is_offered_with_the_setting_off_and_on(builtins, on, client):
    card.apps(builtins, on)
    if client == "at_initialize":
        card.handshake(builtins, ui=True)
    # The card is offered to everyone who may call a tool that points at it; a host without
    # MCP Apps ignores the link. Only the app-only tool waits for the client to declare them.
    app_client = on and client != "undeclared"

    tools = {t["name"]: t for t in request(builtins, client, "tools/list")["result"]["tools"]}
    panel_link = (tools["query_metrics"].get("_meta") or {}).get("ui", {}).get("resourceUri")
    assert panel_link == (PANEL if on else None)
    assert ("answer_card_query" in tools) is app_client

    resources = request(builtins, client, "resources/list")["result"]["resources"]
    assert (PANEL in {r["uri"] for r in resources}) is on

    read = request(builtins, client, "resources/read", {"uri": PANEL})
    if on:
        [content] = read["result"]["contents"]
        assert content["mimeType"] == PANEL_MIME_TYPE and "<html" in content["text"]
    else:
        assert "error" in read and "result" not in read


def test_a_handshake_without_the_extension_gets_no_app_only_tool(builtins):
    card.apps(builtins, True)
    card.handshake(builtins, ui=False)
    listed = request(builtins, "at_initialize", "tools/list")["result"]["tools"]
    tools = {t["name"]: t for t in listed}
    assert "answer_card_query" not in tools
    assert tools["query_metrics"]["_meta"]["ui"]["resourceUri"] == PANEL
