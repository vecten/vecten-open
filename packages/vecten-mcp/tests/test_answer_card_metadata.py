"""The answer card reads the server's presentation metadata instead of guessing it."""

import copy
import importlib.util
import json
import sys
from pathlib import Path
from types import ModuleType
from typing import NotRequired, TypedDict

import pytest


def _sibling(stem: str) -> ModuleType:
    # Every package's test folder is named `tests`, so `from .` can resolve to another package's.
    name = f"answer_card_{stem}"
    if name not in sys.modules:
        path = Path(__file__).with_name(f"test_answer_card_{stem}.py")
        spec = importlib.util.spec_from_file_location(name, path)
        assert spec is not None and spec.loader is not None
        module = importlib.util.module_from_spec(spec)
        sys.modules[name] = module
        spec.loader.exec_module(module)
    return sys.modules[name]


card_browser = _sibling("browser")
ANSWER = card_browser.ANSWER
MONTHS = card_browser.MONTHS
RECEIPT = card_browser.RECEIPT
REQUEST = card_browser.REQUEST
Definitions = card_browser.Definitions
Operation = card_browser.Operation
Receipt = card_browser.Receipt
svg_texts = card_browser.svg_texts
views = card_browser.views

pytestmark = pytest.mark.browser

# The card's fake host and browsers, bound here so pytest finds them as this module's fixtures.
browser = card_browser.browser
host = card_browser.host

SEMI: Operation = {
    "additivity": "semi_additive",
    "rows_may": ["filter", "sort", "sum_across_non_time"],
}
GROUPED = " "


class ColumnInfo(TypedDict):
    kind: str
    label: NotRequired[str]
    unit: NotRequired[str]


class TimeInfo(TypedDict):
    column: str
    grain: str
    as_of: NotRequired[str]
    partial_periods: NotRequired[list[str]]


class PresentedBody(TypedDict):
    """A compiled answer with the server's presentation metadata."""

    resolution: str
    definitions: Definitions
    operations: dict[str, Operation]
    columns: list[str]
    rows: list[list[str]]
    sql: str
    sql_template: str
    receipt: Receipt
    column_info: NotRequired[dict[str, ColumnInfo]]
    time: NotRequired[TimeInfo]
    row_limit: NotRequired[int]
    limit_reached: NotRequired[bool]


class ExplainedRefusal(TypedDict):
    resolution: str
    reason: str
    context: dict[str, str]
    message: str
    sql: None
    receipt: Receipt


Delivered = PresentedBody | ExplainedRefusal


def presented(**extra: object) -> PresentedBody:
    answer: PresentedBody = {
        "resolution": "compiled",
        "definitions": copy.deepcopy(ANSWER["definitions"]),
        "operations": copy.deepcopy(ANSWER["operations"]),
        "columns": list(ANSWER["columns"]),
        "rows": copy.deepcopy(ANSWER["rows"]),
        "sql": ANSWER["sql"],
        "sql_template": ANSWER["sql"],
        "receipt": RECEIPT,
    }
    answer.update(extra)  # ty: ignore[invalid-argument-type]  # each test passes known keys
    return answer


def wrapped(answer: Delivered) -> dict[str, object]:
    return {
        "content": [{"type": "text", "text": json.dumps(answer)}],
        "structuredContent": answer,
        "isError": False,
    }


def deliver(host, answer: Delivered, *, with_request: bool = False):
    if with_request:
        host.evaluate("args => window.input(args)", REQUEST)
    host.evaluate("result => window.deliver(result)", wrapped(answer))
    card = host.frame_locator("#card")
    card.locator("[data-state]").first.wait_for(timeout=5000)
    return card


def test_the_servers_time_column_is_the_axis_without_a_request(host):
    answer = presented(
        operations={"net_revenue": SEMI}, time={"column": "order_month", "grain": "month"}
    )
    card = deliver(host, answer)
    assert views(card) == ["lines", "stacked"]
    assert "Oct 2026" in svg_texts(card.locator("#chart svg text.tick"))


def test_columns_show_the_servers_labels_and_units(host):
    info: dict[str, ColumnInfo] = {
        "country": {"kind": "dimension", "label": "Country"},
        "order_month": {"kind": "time_dimension"},
        "net_revenue": {"kind": "metric", "label": "Net revenue", "unit": "EUR"},
    }
    card = deliver(host, presented(column_info=info))
    headers = card.locator("table thead th")
    assert headers.all_inner_texts() == ["Country", "order_month", "Net revenue (EUR)"]
    assert headers.nth(2).get_attribute("title") == "net_revenue"
    assert "Net revenue (EUR)" in card.locator("#chart-metric").inner_text()


def test_partial_periods_are_named_with_their_as_of_time(host):
    time: TimeInfo = {
        "column": "order_month",
        "grain": "month",
        "as_of": "2026-12-12T09:30:00+00:00",
        "partial_periods": ["2026-12-01"],
    }
    card = deliver(host, presented(time=time))
    note = card.locator("#partial").inner_text()
    assert "Dec 2026" in note and "2026-12-12 09:30 UTC" in note
    assert card.locator("table tbody tr.partial").count() == 4


def test_the_servers_limit_flag_decides_whether_the_result_is_cut(host):
    card = deliver(host, presented(row_limit=12, limit_reached=True))
    assert "12" in card.locator("#limit").inner_text()
    assert card.locator("#chart-cut").count() == 1


def test_a_limit_the_server_says_was_not_reached_shows_no_notice(host):
    template = ANSWER["sql"] + "\nLIMIT 12"
    card = deliver(host, presented(sql_template=template, row_limit=12, limit_reached=False))
    assert card.locator("#limit").count() == 0
    assert card.locator("#chart svg").count() == 1


MESSAGE = "No metric named gross_margin is available to you. Next step: find one with search."


def refusal() -> ExplainedRefusal:
    return {
        "resolution": "refused",
        "reason": "unknown_metric",
        "context": {"metric": "gross_margin"},
        "message": MESSAGE,
        "sql": None,
        "receipt": {**RECEIPT, "id": "01JF4A1K9MZDSECONDRECEIPT0"},
    }


def test_a_refusal_leads_with_the_servers_message(host):
    card = deliver(host, refusal())
    text = card.locator("#refusal").inner_text()
    assert MESSAGE in text and "unknown_metric" in text


def test_a_refused_change_says_the_servers_message(host):
    card = deliver(host, presented(), with_request=True)
    host.evaluate("r => window.replies.push(r)", {"result": wrapped(refusal())})
    card.locator("select#grain").select_option("quarter")
    card.locator("#update-error").wait_for(timeout=5000)
    assert MESSAGE in card.locator("#update-error").inner_text()


def test_chart_figures_are_grouped_like_the_table(host):
    rows = [["DE", "64236.50"], ["FR", "53778.00"]]
    answer = presented(columns=["country", "net_revenue"], rows=rows)
    card = deliver(host, answer)
    labels = svg_texts(card.locator("#chart svg text"))
    assert f"64{GROUPED}236.50" in labels
    assert "64236.50" not in labels


def test_a_time_dimension_grouped_without_a_grain_is_still_the_time_axis(host):
    info: dict[str, ColumnInfo] = {
        "country": {"kind": "dimension"},
        "order_month": {"kind": "time_dimension"},
        "net_revenue": {"kind": "metric"},
    }
    host.evaluate(
        "args => window.input(args)",
        {**REQUEST, "time": None, "dimensions": ["country", "order_month"]},
    )
    card = deliver(host, presented(column_info=info))
    assert card.locator("#chart svg[data-kind='line']").count() == 1
    assert card.locator("#chart svg[data-kind='bar']").count() == 0


NO_GRAIN_INFO: dict[str, ColumnInfo] = {
    "country": {"kind": "dimension"},
    "order_month": {"kind": "time_dimension"},
    "net_revenue": {"kind": "metric"},
}


def without_grain(host, rows: list[list[str]]):
    host.evaluate(
        "args => window.input(args)",
        {**REQUEST, "time": None, "dimensions": ["country", "order_month"]},
    )
    return deliver(host, presented(column_info=NO_GRAIN_INFO, rows=rows))


def test_without_a_grain_month_starts_read_as_months_and_claim_no_grain(host):
    card = without_grain(host, copy.deepcopy(ANSWER["rows"]))
    labels = svg_texts(card.locator("#chart svg text"))
    assert {"Oct 2026", "Nov 2026", "Dec 2026"} <= set(labels)
    assert not any("2026-1" in label for label in labels)
    subtitle = card.locator("#chart-subtitle").inner_text()
    assert "Oct 2026 – Dec 2026" in subtitle
    assert "grain" not in subtitle
    assert card.locator("table tbody tr").first.locator("td").nth(1).inner_text() == MONTHS[0]


def test_without_a_grain_dates_that_are_not_all_month_starts_stay_as_served(host):
    rows = [
        ["DE", "2026-10-01", "1.00"],
        ["DE", "2026-10-02", "2.00"],
        ["DE", "2026-10-03", "3.00"],
    ]
    card = without_grain(host, rows)
    labels = svg_texts(card.locator("#chart svg text"))
    assert "2026-10-01" in labels and "Oct 2026" not in labels


def test_without_a_grain_one_month_start_is_not_enough_to_read_it_as_a_month(host):
    card = without_grain(host, [["DE", "2026-10-01", "1.00"], ["FR", "2026-10-01", "2.00"]])
    assert "Oct 2026" not in " ".join(svg_texts(card.locator("#chart svg text")))
    assert "Oct 2026" not in card.locator("#chart-subtitle").inner_text()
