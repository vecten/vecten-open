import importlib.util
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from vecten_mcp.audit import receipt


def helper(module, name):
    spec = importlib.util.spec_from_file_location(name, Path(__file__).with_name(module + ".py"))
    assert spec is not None and spec.loader is not None
    loaded = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(loaded)
    return loaded


service_fixture = helper("test_tool_service", "card_service_fixture")
builtins = service_fixture.builtins
saved_receipt = service_fixture.saved_receipt
rpc = helper("test_mcp_transport", "card_transport_fixture").rpc

UI_CLIENT = {
    "extensions": {"io.modelcontextprotocol/ui": {"mimeTypes": ["text/html;profile=mcp-app"]}}
}
ROWS = {"columns": ["revenue"], "rows": [[42]], "row_count": 1}


@pytest.fixture
def warehouse(builtins):
    """A fake warehouse that answers every statement and records that it was reached."""
    executed = []

    def execute(caller, sql, parameters, stamp):
        executed.append(sql)
        return {**ROWS, "receipt": dict(stamp)}

    builtins.runtime.queries = SimpleNamespace(
        kind="postgres", execute=execute, setting=lambda name, default, maximum: default
    )
    return executed


def apps(builtins, on):
    builtins.runtime.state.put("settings", "mcp_apps", {"value": on})


def call(builtins, name, arguments, capabilities=UI_CLIENT):
    return rpc(
        builtins.http,
        builtins.token,
        "tools/call",
        {"name": name, "arguments": arguments},
        capabilities,
    ).json()["result"]


def listed(builtins, capabilities=UI_CLIENT):
    tools = rpc(builtins.http, builtins.token, "tools/list", {}, capabilities).json()["result"]
    return {tool["name"]: tool for tool in tools["tools"]}


def audit_row(builtins, result):
    builtins.runtime.audit.flush()
    return builtins.runtime.audit.find(result["_meta"]["vecten/receipt"]["id"])


@pytest.mark.parametrize(("on", "capabilities"), [(False, UI_CLIENT), (True, None), (False, None)])
def test_it_is_neither_listed_nor_callable_unless_apps_are_on_for_an_app_client(
    builtins, warehouse, on, capabilities
):
    apps(builtins, on)
    parent = saved_receipt(builtins)
    assert "answer_card_query" not in listed(builtins, capabilities)
    result = call(
        builtins,
        "answer_card_query",
        {"parent_receipt": parent, "metrics": ["revenue"]},
        capabilities,
    )
    assert result["isError"] and "not available" in result["content"][0]["text"]
    assert warehouse == []


def test_an_app_client_sees_it_as_app_only(builtins, warehouse):
    apps(builtins, True)
    tool = listed(builtins)["answer_card_query"]
    assert tool["_meta"]["ui"]["visibility"] == ["app"]
    assert {"parent_receipt", "metrics"} <= set(tool["inputSchema"]["required"])


def test_it_answers_exactly_as_query_metrics_with_a_new_receipt(builtins, warehouse):
    apps(builtins, True)
    parent = saved_receipt(builtins)
    request = {"metrics": ["revenue"], "dimensions": ["orders.email"]}
    direct = call(builtins, "query_metrics", request)
    card = call(builtins, "answer_card_query", {"parent_receipt": parent, **request})
    assert not card.get("isError"), card
    direct_body = json.loads(direct["content"][0]["text"])
    card_body = json.loads(card["content"][0]["text"])
    assert card_body["receipt"]["id"] not in {parent, direct_body["receipt"]["id"]}
    strip = {"receipt"}
    assert {k: v for k, v in card_body.items() if k not in strip} == {
        k: v for k, v in direct_body.items() if k not in strip
    }
    assert warehouse[0] == warehouse[1]
    assert card["structuredContent"] == card_body


@pytest.mark.parametrize(
    "parent",
    [
        "foreign",
        "unknown",
        "expired",
        "not-an-answer",
        "malformed",
    ],
)
def test_a_parent_that_is_not_the_callers_own_answer_is_refused_before_the_warehouse(
    builtins, warehouse, parent
):
    apps(builtins, True)
    identifier = {
        "foreign": lambda: saved_receipt(builtins, principal="someone-else"),
        "unknown": lambda: receipt(None)["id"],
        "expired": lambda: saved_receipt(builtins, now=1),
        "not-an-answer": lambda: describe_receipt(builtins),
        "malformed": lambda: "not-a-receipt",
    }[parent]()
    result = call(
        builtins, "answer_card_query", {"parent_receipt": identifier, "metrics": ["revenue"]}
    )
    assert result["isError"]
    assert "invalid_parent_receipt" in result["content"][0]["text"]
    assert warehouse == []
    row = audit_row(builtins, result)
    assert row["resolution"] == "refused"
    assert row["refusal_reason"] == "invalid_parent_receipt"


def test_an_earlier_card_query_is_a_valid_parent(builtins, warehouse):
    apps(builtins, True)
    first = call(
        builtins,
        "answer_card_query",
        {"parent_receipt": saved_receipt(builtins), "metrics": ["revenue"]},
    )
    builtins.runtime.audit.flush()
    second = call(
        builtins,
        "answer_card_query",
        {"parent_receipt": first["_meta"]["vecten/receipt"]["id"], "metrics": ["revenue"]},
    )
    assert not second.get("isError"), second


def describe_receipt(builtins):
    result = call(builtins, "describe", {})
    builtins.runtime.audit.flush()
    return result["_meta"]["vecten/receipt"]["id"]


def chain_of(builtins, result):
    return audit_row(builtins, result)["request_chain_id"]


def test_card_queries_join_their_answers_request_chain(builtins, warehouse):
    apps(builtins, True)
    answer = call(builtins, "query_metrics", {"metrics": ["revenue"]})
    builtins.runtime.audit.flush()
    regrouped = call(
        builtins,
        "answer_card_query",
        {
            "parent_receipt": answer["_meta"]["vecten/receipt"]["id"],
            "metrics": ["revenue"],
            "dimensions": ["orders.email"],
        },
    )
    builtins.runtime.audit.flush()
    regrained = call(
        builtins,
        "answer_card_query",
        {"parent_receipt": regrouped["_meta"]["vecten/receipt"]["id"], "metrics": ["revenue"]},
    )
    chain = chain_of(builtins, answer)
    assert chain_of(builtins, regrouped) == chain_of(builtins, regrained) == chain
    assert regrained["_meta"]["vecten/request_chain_id"] == chain


def test_a_refused_card_query_keeps_its_own_chain(builtins, warehouse):
    apps(builtins, True)
    result = call(
        builtins,
        "answer_card_query",
        {
            "parent_receipt": saved_receipt(builtins, principal="someone-else"),
            "metrics": ["revenue"],
        },
    )
    assert chain_of(builtins, result) == result["_meta"]["vecten/receipt"]["id"]


def test_the_server_accepts_the_report_the_card_builds(builtins, warehouse):
    parent = saved_receipt(builtins)
    request = {"metrics": ["revenue"], "question": "Sales?"}
    report = {
        "question": "Sales?",
        "expected": "Revenue excluding refunds",
        "returned": json.dumps({"rows": [[42]]}, indent=2),
        "tool_calls": [
            {"name": "query_metrics", "arguments": request, "receipt": parent},
            {
                "name": "answer_card_query",
                "arguments": {**request, "dimensions": ["orders.email"], "parent_receipt": parent},
                "receipt": receipt(None)["id"],
            },
        ],
        "category": "wrong definition",
        "raised_by": "user",
    }
    result = call(builtins, "report_feedback", report, capabilities=None)
    assert not result.get("isError"), result
    stored = builtins.runtime.state.get("feedback", json.loads(result["content"][0]["text"])["id"])
    assert stored["raised_by"] == "user" and stored["category"] == "wrong definition"
    kept = [json.loads(c["text"]) for c in stored["evidence"]["tool_calls"]]
    assert [(c["name"], c["receipt"]) for c in kept] == [
        (c["name"], c["receipt"]) for c in report["tool_calls"]
    ]


HANDSHAKE_PROTOCOL = "2025-11-25"


def legacy(builtins, method, params=None, token=None):
    """A client on the older handshake: capabilities at initialize only, none per request."""
    headers = {
        "Accept": "application/json, text/event-stream",
        "MCP-Protocol-Version": HANDSHAKE_PROTOCOL,
        "Authorization": "Bearer " + (token or builtins.token),
    }
    message = {"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}}
    reply = builtins.http.post("/mcp", headers=headers, json=message).json()
    assert "error" not in reply, reply
    return reply["result"]


def handshake(builtins, *, ui, token=None):
    capabilities = {"extensions": UI_CLIENT["extensions"]} if ui else {}
    legacy(
        builtins,
        "initialize",
        {
            "protocolVersion": HANDSHAKE_PROTOCOL,
            "capabilities": capabilities,
            "clientInfo": {"name": "handshake-client", "version": "1"},
        },
        token,
    )


def legacy_tools(builtins, token=None):
    return {t["name"]: t for t in legacy(builtins, "tools/list", {}, token)["tools"]}


def second_session(builtins):
    oauth = builtins.runtime.oauth
    credentials = oauth.service_credentials(builtins.principal["id"])
    return oauth.client_credentials(
        credentials["client_id"], credentials["client_secret"], oauth.resource
    )["access_token"]


def test_a_session_that_declared_the_extension_at_initialize_is_an_app_client(builtins, warehouse):
    apps(builtins, True)
    handshake(builtins, ui=True)
    tool = legacy_tools(builtins)["answer_card_query"]
    assert tool["_meta"]["ui"]["visibility"] == ["app"]
    answer = legacy(
        builtins, "tools/call", {"name": "query_metrics", "arguments": {"metrics": ["revenue"]}}
    )
    assert answer["structuredContent"] == json.loads(answer["content"][0]["text"])
    builtins.runtime.audit.flush()
    changed = legacy(
        builtins,
        "tools/call",
        {
            "name": "answer_card_query",
            "arguments": {
                "metrics": ["revenue"],
                "parent_receipt": answer["_meta"]["vecten/receipt"]["id"],
            },
        },
    )
    assert not changed.get("isError"), changed


def test_a_session_that_did_not_declare_it_gets_no_app_only_tool_and_is_told_why(
    builtins, warehouse
):
    apps(builtins, True)
    handshake(builtins, ui=False)
    assert "answer_card_query" not in legacy_tools(builtins)
    answer = legacy(
        builtins, "tools/call", {"name": "query_metrics", "arguments": {"metrics": ["revenue"]}}
    )
    assert "structuredContent" not in answer
    refused = legacy(
        builtins,
        "tools/call",
        {"name": "answer_card_query", "arguments": {"metrics": ["revenue"], "parent_receipt": "x"}},
    )
    assert refused["isError"]
    assert "answer panels are not available to this client" in refused["content"][0]["text"]
    assert "groups" not in refused["content"][0]["text"]


def test_the_declaration_belongs_to_one_session_and_a_later_handshake_replaces_it(
    builtins, warehouse
):
    apps(builtins, True)
    handshake(builtins, ui=True)
    other = second_session(builtins)
    assert "answer_card_query" not in legacy_tools(builtins, other)
    handshake(builtins, ui=False)
    assert "answer_card_query" not in legacy_tools(builtins)


def test_with_apps_off_a_declared_session_gets_nothing(builtins, warehouse):
    apps(builtins, False)
    handshake(builtins, ui=True)
    tools = legacy_tools(builtins)
    assert "answer_card_query" not in tools
    assert "ui" not in (tools["query_metrics"].get("_meta") or {})
