"""What the server tells the agent about answering with it, on either handshake, and how
query_metrics describes itself to an agent that loads tools on demand."""

import importlib.util
from pathlib import Path

import pytest


def helper(module, name):
    spec = importlib.util.spec_from_file_location(name, Path(__file__).with_name(module + ".py"))
    assert spec is not None and spec.loader is not None
    loaded = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(loaded)
    return loaded


service_fixture = helper("test_tool_service", "instructions_service_fixture")
builtins = service_fixture.builtins
card = helper("test_answer_card_query", "instructions_card_fixture")

CURRENT_PROTOCOL = "2026-07-28"
ALWAYS_LOAD = "anthropic/alwaysLoad"


def initialize_instructions(builtins) -> str:
    result = card.legacy(
        builtins,
        "initialize",
        {
            "protocolVersion": card.HANDSHAKE_PROTOCOL,
            "capabilities": {"extensions": card.UI_CLIENT["extensions"]},
            "clientInfo": {"name": "instructions-client", "version": "1"},
        },
    )
    return result["instructions"]


def discover_instructions(builtins) -> str:
    headers = {
        "Accept": "application/json, text/event-stream",
        "MCP-Protocol-Version": CURRENT_PROTOCOL,
        "Authorization": "Bearer " + builtins.token,
        "mcp-method": "server/discover",
    }
    meta = {
        "io.modelcontextprotocol/protocolVersion": CURRENT_PROTOCOL,
        "io.modelcontextprotocol/clientCapabilities": {},
    }
    message = {"jsonrpc": "2.0", "id": 1, "method": "server/discover", "params": {"_meta": meta}}
    reply = builtins.http.post("/mcp", headers=headers, json=message).json()
    assert "error" not in reply, reply
    return reply["result"]["instructions"]


@pytest.mark.parametrize("read", [initialize_instructions, discover_instructions])
def test_every_client_is_told_to_answer_metric_questions_with_vecten(builtins, read):
    text = read(builtins)
    assert "query_metrics" in text and "search" in text and "describe" in text
    assert "governed" in text
    assert "receipt" in text
    # Other sources stay available when Vecten refuses or the person asks for them.
    assert "refuses" in text and "asks" in text


def test_the_instructions_leave_the_chart_and_table_to_the_answer_card(builtins):
    text = initialize_instructions(builtins)
    assert "answer card" in text
    assert "redraw" in text and "reprint" in text


def test_the_instructions_ask_for_a_grain_on_a_question_over_time(builtins):
    text = initialize_instructions(builtins)
    assert "over time" in text and "`time`" in text and "grain" in text
    assert "partial" in text


def test_both_handshakes_carry_the_same_instructions(builtins):
    assert initialize_instructions(builtins) == discover_instructions(builtins)


def test_query_metrics_says_which_questions_it_answers(builtins):
    tools = card.legacy_tools(builtins)
    description = tools["query_metrics"]["description"]
    assert "organisation's metrics" in description
    assert "governed" in description


def test_the_answering_tools_ask_to_load_up_front_and_no_other_tool_does(builtins):
    tools = card.legacy_tools(builtins)
    loaded = {name for name, tool in tools.items() if (tool.get("_meta") or {}).get(ALWAYS_LOAD)}
    assert loaded == {"search", "describe", "query_metrics"}
    assert tools["query_metrics"]["_meta"][ALWAYS_LOAD] is True


def test_the_instructions_are_the_guidance_the_plugin_skill_carries():
    from vecten_mcp.server_instructions import SERVER_INSTRUCTIONS
    from vecten_shared.agent_guidance import ANSWER_GUIDANCE

    assert SERVER_INSTRUCTIONS == ANSWER_GUIDANCE
