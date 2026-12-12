"""What a query_metrics answer says about presenting it: time column, partial periods, columns."""

import datetime
import importlib.util
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from vecten_mcp.queries import json_value


def helper(module, name):
    spec = importlib.util.spec_from_file_location(name, Path(__file__).with_name(module + ".py"))
    assert spec is not None and spec.loader is not None
    loaded = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(loaded)
    return loaded


card = helper("test_answer_card_query", "presentation_card_fixture")
builtins = card.builtins
PAST = datetime.datetime(2000, 1, 1)
FUTURE = datetime.datetime(2999, 1, 1)


@pytest.fixture
def dated(builtins):
    """The builtins model with a labelled time dimension and a metric in EUR, and a warehouse
    answering one past and one future month."""
    path = builtins.osi / "datasets.json"
    doc = json.loads(path.read_text())
    model = doc["semantic_model"][0]
    model["datasets"][0]["fields"].append(
        {
            "name": "order_date",
            "expression": {"dialects": [{"dialect": "ANSI_SQL", "expression": "order_date"}]},
            "dimension": {"is_time": True},
        }
    )
    model["metrics"][0]["custom_extensions"] = [
        {"vendor_name": "COMMON", "data": json.dumps({"vecten": {"unit": "EUR"}})}
    ]
    path.write_text(json.dumps(doc))
    builtins.runtime.model.reload()

    def execute(caller, sql, parameters, stamp):
        return {
            "columns": ["order_date", "revenue"],
            "rows": json_value([[PAST, 7], [FUTURE, 8], [None, 1]]),
            "receipt": dict(stamp),
            "row_limit": 1000,
            "limit_reached": False,
        }

    builtins.runtime.queries = SimpleNamespace(
        kind="postgres", execute=execute, setting=lambda name, default, maximum: default
    )
    return builtins


def body(result):
    assert not result.get("isError"), result
    return json.loads(result["content"][0]["text"])


def test_a_time_grained_answer_names_its_time_column_and_partial_periods(dated):
    card.apps(dated, True)
    result = card.call(dated, "query_metrics", {"metrics": ["revenue"], "time": {"grain": "month"}})
    answer = body(result)
    as_of = datetime.datetime.fromisoformat(answer["time"].pop("as_of"))
    assert as_of.utcoffset() == datetime.timedelta(0)
    assert as_of.timestamp() == pytest.approx(answer["receipt"]["issued_at"], abs=1)
    assert answer["time"] == {
        "column": "order_date",
        "grain": "month",
        "partial_periods": [FUTURE.isoformat()],
    }
    assert answer["column_info"] == {
        "order_date": {"kind": "time_dimension"},
        "revenue": {"kind": "metric", "unit": "EUR"},
    }
    assert result["structuredContent"] == json.loads(result["content"][0]["text"])


def test_the_request_range_marks_a_cut_period_partial(dated):
    query = {"metrics": ["revenue"], "time": {"grain": "year", "start": "2000-06-01"}}
    answer = body(card.call(dated, "query_metrics", query, None))
    assert answer["time"]["partial_periods"] == [PAST.isoformat(), FUTURE.isoformat()]


def test_an_answer_without_a_grain_carries_no_time(dated):
    query = {"metrics": ["revenue"], "time": {"start": "2000-01-01"}}
    answer = body(card.call(dated, "query_metrics", query, None))
    assert "time" not in answer
    assert answer["column_info"] == {"revenue": {"kind": "metric", "unit": "EUR"}}


def test_a_refusal_carries_its_message(dated):
    answer = body(card.call(dated, "query_metrics", {"metrics": ["revenu"]}, None))
    assert answer["reason"] == "unknown_metric"
    assert "revenu" in answer["message"] and "Next step:" in answer["message"]
