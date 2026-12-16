"""The answer card in a real browser, framed by a fake MCP Apps host."""

import copy
import json
from importlib.resources import files
from typing import NotRequired, TypedDict

import pytest

pytestmark = pytest.mark.browser


class Receipt(TypedDict):
    id: str
    model: str
    issued_at: NotRequired[float]


class Metric(TypedDict):
    expression: str
    verified: str | None


class Definitions(TypedDict):
    source: str
    fields: dict[str, dict[str, str]]
    metrics: dict[str, Metric]


class Operation(TypedDict):
    additivity: str
    rows_may: list[str]


class AnswerBody(TypedDict):
    """A compiled query_metrics response, as the card receives it."""

    resolution: str
    datasets: list[str]
    definitions: Definitions
    operations: NotRequired[dict[str, Operation]]
    columns: list[str]
    rows: list[list[str]]
    sql: str
    sql_template: str
    receipt: Receipt


class RefusalBody(TypedDict):
    resolution: str
    reason: str
    context: dict[str, str]
    skeleton: NotRequired[str]
    sql: NotRequired[None]
    receipt: Receipt


class ErrorBody(TypedDict):
    error: str


class MalformedBody(TypedDict):
    resolution: str
    columns: list[str]
    rows: str


type Body = AnswerBody | RefusalBody | ErrorBody | MalformedBody


class TextBlock(TypedDict):
    type: str
    text: str


class ToolResult(TypedDict):
    content: list[TextBlock]
    structuredContent: Body
    isError: bool
    _meta: dict[str, Receipt]


class Reply(TypedDict):
    result: ToolResult


class TimeRequest(TypedDict):
    dimension: str
    grain: str


class Ordering(TypedDict):
    field: str
    dir: str


class MetricRequest(TypedDict):
    metrics: list[str]
    dimensions: list[str]
    time: NotRequired[TimeRequest]
    order_by: NotRequired[list[Ordering]]
    question: str


class SqlRequest(TypedDict):
    sql: str
    question: str


CARD = files("vecten_mcp").joinpath("assets/panels/answer-card.html").read_text(encoding="utf-8")

# Plays the host side of the MCP Apps handshake and records what the card sends.
HOST = """<!DOCTYPE html><html><body><iframe id="card" style="width:900px;height:900px"></iframe>
<script>
  window.sent = [];
  const frame = document.getElementById("card");
  window.addEventListener("message", (event) => {
    if (event.source !== frame.contentWindow) return;
    const message = event.data;
    window.sent.push(message);
    if (message.method === "ui/initialize") {
      frame.contentWindow.postMessage({
        jsonrpc: "2.0", id: message.id,
        result: {
          protocolVersion: message.params.protocolVersion,
          hostInfo: {name: "fake-host", version: "0"},
          hostCapabilities: {},
          hostContext: {theme: "light"},
        },
      }, "*");
    }
  });
  window.deliver = (result) => frame.contentWindow.postMessage(
    {jsonrpc: "2.0", method: "ui/notifications/tool-result", params: result}, "*");
  window.input = (args) => frame.contentWindow.postMessage(
    {jsonrpc: "2.0", method: "ui/notifications/tool-input", params: {arguments: args}}, "*");
  window.calls = []; window.contexts = []; window.replies = [];
  window.addEventListener("message", (event) => {
    if (event.source !== frame.contentWindow) return;
    const message = event.data;
    if (message.method === "tools/call") {
      window.calls.push(message.params);
      const reply = window.replies.shift();
      frame.contentWindow.postMessage(reply.error
        ? {jsonrpc: "2.0", id: message.id, error: reply.error}
        : {jsonrpc: "2.0", id: message.id, result: reply.result}, "*");
    }
    if (message.method === "ui/update-model-context") {
      window.contexts.push(message.params);
      frame.contentWindow.postMessage({jsonrpc: "2.0", id: message.id, result: {}}, "*");
    }
  });
</script></body></html>"""

RECEIPT: Receipt = {
    "id": "01JF3Q8M2ZK4ABCDEFGHJKMNPQ",
    "issued_at": 1796000000.0,
    "model": "local:abc123",
}
MONTHS = ["2026-10-01", "2026-11-01", "2026-12-01"]
COUNTRIES = ["DE", "FR", "NL", "PL"]
SQL = 'SELECT country AS "country", order_month AS "order_month", SUM(...)'
ANSWER: AnswerBody = {
    "resolution": "compiled",
    "datasets": ["sales_order"],
    "definitions": {
        "source": "warehouse.marts.sales_order",
        "fields": {"sales_order.country": {"expression": "country"}},
        "metrics": {
            "net_revenue": {
                "expression": "SUM(CASE WHEN status = 'paid' THEN amount ELSE 0 END)",
                "verified": None,
            }
        },
    },
    "operations": {
        "net_revenue": {
            "additivity": "additive",
            "rows_may": ["filter", "sort", "sum_across_dimensions"],
        }
    },
    "columns": ["country", "order_month", "net_revenue"],
    "rows": [
        [country, month, f"{1000 + i * 10 + j}.50"]
        for i, country in enumerate(COUNTRIES)
        for j, month in enumerate(MONTHS)
    ],
    "sql": SQL,
    "sql_template": SQL + "\nLIMIT 1000",
    "receipt": RECEIPT,
}


def result(body: Body, *, is_error: bool = False, receipt: Receipt = RECEIPT) -> ToolResult:
    return {
        "content": [{"type": "text", "text": json.dumps(body, indent=2)}],
        "structuredContent": body,
        "isError": is_error,
        "_meta": {"vecten/receipt": receipt},
    }


@pytest.fixture(params=["chromium", "webkit"])
def browser(request):
    from playwright.sync_api import sync_playwright

    with sync_playwright() as playwright:
        browser = getattr(playwright, request.param).launch()
        try:
            yield browser
        finally:
            browser.close()


WIDE = 900
NARROW = 420


def opened(browser, width: int):
    page = browser.new_page()
    page.set_content(HOST.replace("width:900px", f"width:{width}px"))
    page.evaluate("html => { document.getElementById('card').srcdoc = html; }", CARD)
    page.wait_for_function(
        "window.sent.some(m => m.method === 'ui/notifications/initialized')", timeout=5000
    )
    return page


@pytest.fixture
def host(browser):
    page = opened(browser, WIDE)
    yield page
    page.close()


@pytest.fixture
def narrow_host(browser):
    """A host whose chat column is phone-narrow."""
    page = opened(browser, NARROW)
    yield page
    page.close()


def svg_texts(locator):
    """SVG text has no innerText, so read textContent."""
    return locator.evaluate_all("ts => ts.map(t => t.textContent)")


def show(host, body: Body, *, is_error: bool = False):
    host.evaluate("result => window.deliver(result)", result(body, is_error=is_error))
    card = host.frame_locator("#card")
    card.locator("[data-state]").first.wait_for(timeout=5000)
    return card


def test_the_card_completes_the_host_handshake_before_anything_else(host):
    methods = [m.get("method") for m in host.evaluate("window.sent")]
    assert methods[0] == "ui/initialize"
    assert methods.index("ui/notifications/initialized") > 0


def test_a_compiled_answer_shows_its_table_receipt_definitions_and_closed_sql(host):
    card = show(host, ANSWER)
    assert card.locator("[data-state]").get_attribute("data-state") == "answer"
    assert card.locator("table thead th").all_inner_texts() == ANSWER["columns"]
    assert card.locator("table tbody tr").count() == len(ANSWER["rows"])
    assert card.locator("table tbody tr").first.locator("td").all_inner_texts() == [
        "DE",
        "2026-10-01",
        "1\u202f000.50",
    ]
    open_provenance(card)
    assert RECEIPT["id"] in card.locator("#receipt").inner_text()
    definitions = card.locator("#definitions").inner_text()
    assert "net_revenue" in definitions and "status = 'paid'" in definitions
    assert "Not verified" in definitions
    sql = card.locator("details#sql")
    assert sql.get_attribute("open") is None
    assert "SELECT country" in sql.locator("pre").text_content()


def test_a_time_dimension_draws_one_line_per_series(host):
    card = show(host, ANSWER)
    chart = card.locator("#chart svg[data-kind='line']")
    assert chart.count() == 1
    assert chart.locator("path[data-series]").count() == len(COUNTRIES)
    assert (
        sorted(
            chart.locator("path[data-series]").evaluate_all("ps => ps.map(p => p.dataset.series)")
        )
        == COUNTRIES
    )


def test_a_single_category_dimension_draws_one_bar_per_row(host):
    body = copy.deepcopy(ANSWER)
    body["columns"] = ["country", "net_revenue"]
    body["rows"] = [[c, f"{100 * (i + 1)}.00"] for i, c in enumerate(COUNTRIES)]
    card = show(host, body)
    chart = card.locator("#chart svg[data-kind='bar']")
    assert chart.locator("rect[data-row]").count() == len(COUNTRIES)


# Value-axis ticks are round scale marks the card chooses, not figures: they sit in the axis
# group, hidden from assistive technology, and every other printed number is served.
DATA_TEXT = "#chart svg text:not(.y-tick)"


def test_the_chart_shows_no_value_the_server_did_not_return(host):
    card = show(host, ANSWER)
    shown = svg_texts(card.locator(DATA_TEXT))
    served = {str(cell) for row in ANSWER["rows"] for cell in row}
    numbers = [t for t in shown if t and t[0].isdigit() and t not in MONTHS]
    # Grouping inserts a separator between served digits and changes none of them.
    assert all(t.replace("\u202f", "") in served for t in numbers), numbers
    ticks = card.locator("#chart svg text.y-tick")
    assert ticks.count() > 0
    assert (
        ticks.count() == card.locator("#chart svg g.y-axis[aria-hidden='true'] text.y-tick").count()
    )
    card.locator("#chart .chart-figure").focus()
    listed = card.locator("#chart .chart-tip li b").all_text_contents()
    assert listed and all(t.replace("\u202f", "") in served for t in listed), listed


@pytest.mark.parametrize(("returned", "noticed"), [(3, True), (2, False)])
def test_hitting_the_row_limit_says_so(host, returned, noticed):
    body = copy.deepcopy(ANSWER)
    body["rows"] = body["rows"][:returned]
    body["sql_template"] = body["sql_template"].replace("LIMIT 1000", "LIMIT 3")
    card = show(host, body)
    notice = card.locator("#limit")
    assert (notice.count() == 1) is noticed
    if noticed:
        assert "3 rows" in notice.inner_text()


def test_a_refusal_shows_its_reason_and_context_and_no_figures(host):
    refusal: RefusalBody = {
        "resolution": "refused",
        "reason": "unknown_field",
        "context": {"field": "sales_order.nope"},
        "skeleton": "SELECT /* complete the calculation */ * FROM warehouse.marts.sales_order",
        "sql": None,
        "receipt": RECEIPT,
    }
    card = show(host, refusal)
    assert card.locator("[data-state]").get_attribute("data-state") == "refused"
    text = card.locator("#refusal").inner_text()
    assert "unknown_field" in text and "sales_order.nope" in text
    assert card.locator("table").count() == 0 and card.locator("#chart svg").count() == 0
    assert RECEIPT["id"] in card.locator("#receipt").inner_text()


def test_an_error_shows_the_servers_text(host):
    card = show(host, {"error": "Tool execution failed"}, is_error=True)
    assert card.locator("[data-state]").get_attribute("data-state") == "error"
    assert card.locator("#error").inner_text() == "Tool execution failed"


def test_markup_in_a_value_is_shown_as_text_and_never_runs(host):
    body = copy.deepcopy(ANSWER)
    hostile = '<img src=x onerror="window.parent.pwned=1">'
    body["rows"][0][0] = hostile
    body["columns"][0] = "<b>country</b>"
    card = show(host, body)
    assert card.locator("table tbody tr").first.locator("td").first.inner_text() == hostile
    assert card.locator("table thead th").first.inner_text() == "<b>country</b>"
    assert card.locator("img").count() == 0 and card.locator("b").count() == 0
    host.wait_for_timeout(200)
    assert host.evaluate("window.pwned") is None


def classed(additivity: str, *, operations: bool = True) -> AnswerBody:
    body = copy.deepcopy(ANSWER)
    rows_may = {
        "additive": ["filter", "sort", "sum_across_dimensions"],
        "semi_additive": ["filter", "sort", "sum_across_non_time"],
        "non_additive": ["filter", "sort"],
    }[additivity]
    body["operations"] = {"net_revenue": {"additivity": additivity, "rows_may": rows_may}}
    if not operations:
        del body["operations"]
    return body


def views(card):
    """The chart views on offer; the switch always offers the table besides."""
    return card.locator("#views button:not([data-view='table'])").evaluate_all(
        "bs => bs.map(b => b.dataset.view)"
    )


def open_provenance(card):
    """Opens "How this was answered": closed, it renders none of its text."""
    card.locator("#provenance:not([open]) > summary").click()


@pytest.mark.parametrize("additivity", ["additive", "semi_additive"])
def test_a_metric_that_may_be_summed_across_its_series_offers_a_stacked_view(host, additivity):
    card = asked(host, REQUEST, classed(additivity))
    assert views(card) == ["lines", "stacked"]
    assert card.locator("#chart svg[data-kind='line']").count() == 1
    card.locator("#views button[data-view='stacked']").click()
    stacked = card.locator("#chart svg[data-kind='stacked']")
    assert stacked.count() == 1
    assert stacked.locator("rect[data-row]").count() == len(ANSWER["rows"])
    served = {str(cell) for row in ANSWER["rows"] for cell in row}
    printed = [t for t in svg_texts(stacked.locator("text:not(.y-tick)")) if t and t[0].isdigit()]
    assert all(t in served for t in printed if t not in MONTHS), printed


@pytest.mark.parametrize(
    ("body", "reason"),
    [
        (classed("non_additive"), "does not add up"),
        (classed("additive", operations=False), "additivity"),
    ],
)
def test_no_stacked_view_where_the_server_does_not_allow_summing(host, body, reason):
    card = show(host, body)
    assert "stacked" not in views(card)
    assert card.locator("#chart svg[data-kind='stacked']").count() == 0
    assert reason in card.locator("#no-stack").inner_text()


def test_a_single_series_offers_nothing_to_stack(host):
    body = classed("additive")
    body["columns"] = ["order_month", "net_revenue"]
    body["rows"] = [[month, f"{100 + i}.00"] for i, month in enumerate(MONTHS)]
    card = show(host, body)
    assert views(card) == ["lines"]
    assert card.locator("#no-stack").count() == 0


@pytest.mark.parametrize("additivity", ["additive", "semi_additive", "non_additive"])
def test_the_table_never_gains_a_total_row(host, additivity):
    card = show(host, classed(additivity))
    card.locator("#views button[data-view='table']").click()
    assert card.locator("table").is_visible()
    assert card.locator("table tbody tr").count() == len(ANSWER["rows"])
    assert card.locator("tfoot").count() == 0
    assert "total" not in card.locator("table").inner_text().lower()


REQUEST: MetricRequest = {
    "metrics": ["net_revenue"],
    "dimensions": ["sales_order.country"],
    "time": {"dimension": "sales_order.order_month", "grain": "month"},
    "question": "Net revenue by country by month?",
}
SECOND: Receipt = {**RECEIPT, "id": "01JF4A1K9MZDSECONDRECEIPT0"}
THIRD: Receipt = {**RECEIPT, "id": "01JF4A3R2QWETHIRDRECEIPT00"}


def answered(receipt: Receipt) -> Reply:
    body = copy.deepcopy(ANSWER)
    body["receipt"] = receipt
    return {"result": result(body, receipt=receipt)}


def asked(host, request: MetricRequest | SqlRequest = REQUEST, body: Body = ANSWER):
    host.evaluate("args => window.input(args)", request)
    return show(host, body)


def wait_receipt(card, receipt):
    # The receipt sits in the closed provenance disclosure, so it is attached, not visible.
    card.locator("#receipt", has_text=receipt["id"]).wait_for(state="attached", timeout=5000)


def test_changing_the_grain_asks_the_server_and_tells_the_model(host):
    card = asked(host)
    host.evaluate("r => window.replies.push(r)", answered(SECOND))
    card.locator("select#grain").select_option("quarter")
    wait_receipt(card, SECOND)
    [sent] = host.evaluate("window.calls")
    assert sent["name"] == "answer_card_query"
    assert sent["arguments"] == {
        **REQUEST,
        "time": {"dimension": "sales_order.order_month", "grain": "quarter"},
        "parent_receipt": RECEIPT["id"],
    }
    host.wait_for_function("window.contexts.length === 1", timeout=5000)
    [update] = host.evaluate("window.contexts")
    told = update["content"][0]["text"]
    assert SECOND["id"] in told and "quarter" in told
    assert not any(ch.isdigit() for ch in told.replace(SECOND["id"], "").replace(RECEIPT["id"], ""))


def test_each_change_names_the_answer_it_changes_as_its_parent(host):
    card = asked(host)
    host.evaluate("r => window.replies.push(r)", answered(SECOND))
    card.locator("select#grain").select_option("year")
    wait_receipt(card, SECOND)
    host.evaluate("r => window.replies.push(r)", answered(THIRD))
    card.locator("button[data-drop='sales_order.country']").click()
    wait_receipt(card, THIRD)
    first, second = host.evaluate("window.calls")
    assert first["arguments"]["parent_receipt"] == RECEIPT["id"]
    assert second["arguments"]["parent_receipt"] == SECOND["id"]
    assert second["arguments"]["dimensions"] == []
    assert second["arguments"]["time"]["grain"] == "year"


GROUPED_AND_SORTED: MetricRequest = {
    "metrics": ["net_revenue"],
    "dimensions": ["sales_order.country", "sales_order.order_month"],
    "order_by": [
        {"field": "sales_order.order_month", "dir": "asc"},
        {"field": "net_revenue", "dir": "desc"},
    ],
    "question": "Net revenue by country by month?",
}


def test_dropping_a_dimension_also_stops_sorting_by_it(host):
    card = asked(host, GROUPED_AND_SORTED)
    host.evaluate("r => window.replies.push(r)", answered(SECOND))
    card.locator("button[data-drop='sales_order.order_month']").click()
    wait_receipt(card, SECOND)
    [sent] = host.evaluate("window.calls")
    assert sent["arguments"]["dimensions"] == ["sales_order.country"]
    assert sent["arguments"]["order_by"] == [{"field": "net_revenue", "dir": "desc"}]


def test_dropping_the_only_sorted_dimension_sends_no_ordering(host):
    only: MetricRequest = {
        **GROUPED_AND_SORTED,
        "order_by": [{"field": "sales_order.order_month", "dir": "asc"}],
    }
    card = asked(host, only)
    host.evaluate("r => window.replies.push(r)", answered(SECOND))
    card.locator("button[data-drop='sales_order.order_month']").click()
    wait_receipt(card, SECOND)
    [sent] = host.evaluate("window.calls")
    assert "order_by" not in sent["arguments"]


def test_the_original_answer_comes_back_without_a_query(host):
    card = asked(host)
    host.evaluate("r => window.replies.push(r)", answered(SECOND))
    card.locator("button[data-drop='sales_order.country']").click()
    wait_receipt(card, SECOND)
    card.locator("button#original").click()
    wait_receipt(card, RECEIPT)
    assert len(host.evaluate("window.calls")) == 1
    host.wait_for_function("window.contexts.length === 2", timeout=5000)
    assert RECEIPT["id"] in host.evaluate("window.contexts")[1]["content"][0]["text"]
    assert card.locator("button#original").count() == 0


def test_a_failed_change_keeps_the_answer_and_does_not_tell_the_model(host):
    card = asked(host)
    host.evaluate(
        "r => window.replies.push(r)", {"error": {"code": -32603, "message": "host refused"}}
    )
    card.locator("select#grain").select_option("week")
    card.locator("#update-error").wait_for(timeout=5000)
    assert RECEIPT["id"] in card.locator("#receipt").text_content()
    assert host.evaluate("window.contexts") == []


@pytest.mark.parametrize(
    "request_",
    [None, {"sql": "SELECT 1", "question": "q"}],
    ids=["no-input", "sql-exec"],
)
def test_no_controls_without_a_metric_request(host, request_):
    card = asked(host, request_) if request_ else show(host, ANSWER)
    assert card.locator("#controls").count() == 0


REPORT_ID = "01JF5REPORTIDABCDEFGHJKMN0"
ACCEPTED = {
    "result": {
        "content": [{"type": "text", "text": json.dumps({"id": REPORT_ID, "status": "accepted"})}]
    }
}


def report(card, category="wrong definition", expected="Revenue excluding refunds"):
    card.locator("button#report-open").click()
    card.locator("select#report-category").select_option(category)
    card.locator("textarea#report-expected").fill(expected)
    card.locator("button#report-send").click()


def test_a_report_sends_the_original_call_and_every_change_as_the_person(host):
    card = asked(host)
    host.evaluate("r => window.replies.push(r)", answered(SECOND))
    card.locator("select#grain").select_option("quarter")
    wait_receipt(card, SECOND)
    host.evaluate("r => window.replies.push(r)", ACCEPTED)
    report(card)
    card.locator("#report-status", has_text=REPORT_ID).wait_for(timeout=5000)
    sent = host.evaluate("window.calls")[-1]
    assert sent["name"] == "report_feedback"
    arguments = sent["arguments"]
    assert arguments["raised_by"] == "user"
    assert arguments["category"] == "wrong definition"
    assert arguments["expected"] == "Revenue excluding refunds"
    assert arguments["question"] == REQUEST["question"]
    assert arguments["returned"] == answered(SECOND)["result"]["content"][0]["text"]
    quarterly = {**REQUEST, "time": {**REQUEST["time"], "grain": "quarter"}}
    assert arguments["tool_calls"] == [
        {"name": "query_metrics", "arguments": REQUEST, "receipt": RECEIPT["id"]},
        {
            "name": "answer_card_query",
            "arguments": {**quarterly, "parent_receipt": RECEIPT["id"]},
            "receipt": SECOND["id"],
        },
    ]
    assert card.locator("form#report").count() == 0


def test_the_report_keeps_the_original_call_and_the_latest_changes_within_twenty(host):
    card = asked(host)
    grains = ["quarter", "year"] * 11
    for index, grain in enumerate(grains):
        receipt: Receipt = {**RECEIPT, "id": f"01JF6CHANGE{index:015d}"}
        host.evaluate("r => window.replies.push(r)", answered(receipt))
        card.locator("select#grain").select_option(grain)
        wait_receipt(card, receipt)
    host.evaluate("r => window.replies.push(r)", ACCEPTED)
    report(card, "wrong value", "Smaller")
    card.locator("#report-status", has_text=REPORT_ID).wait_for(timeout=5000)
    calls = host.evaluate("window.calls")[-1]["arguments"]["tool_calls"]
    assert len(calls) == 20
    assert calls[0]["receipt"] == RECEIPT["id"]
    assert calls[-1]["receipt"] == f"01JF6CHANGE{len(grains) - 1:015d}"


def test_a_report_needs_a_category_and_what_was_expected(host):
    card = asked(host)
    card.locator("button#report-open").click()
    card.locator("button#report-send").click()
    card.locator("textarea#report-expected").fill("Something")
    card.locator("button#report-send").click()
    host.wait_for_timeout(300)
    assert host.evaluate("window.calls") == []


def test_a_failed_report_keeps_the_form_and_says_so(host):
    card = asked(host)
    host.evaluate(
        "r => window.replies.push(r)", {"error": {"code": -32603, "message": "rate limited"}}
    )
    report(card)
    card.locator("#report-status", has_text="rate limited").wait_for(timeout=5000)
    assert card.locator("textarea#report-expected").input_value() == "Revenue excluding refunds"


def test_the_form_offers_exactly_the_servers_categories(host):
    from vecten_mcp.tool_service import CATEGORIES

    card = asked(host)
    card.locator("button#report-open").click()
    offered = card.locator("select#report-category option").evaluate_all(
        "os => os.map(o => o.value).filter(Boolean)"
    )
    assert offered == list(CATEGORIES)


HOSTILE = (
    '<img src=x onerror="parent.pwned=1"><script>parent.pwned=2</script>'
    '<a href="javascript:parent.pwned=3">link</a>'
)


def planted(place: str) -> tuple[MetricRequest, Body, str]:
    """A request, a body and where the hostile value must show up as text."""
    request, body = copy.deepcopy(REQUEST), copy.deepcopy(ANSWER)
    if place == "question":
        request["question"] = HOSTILE
        return request, body, "#question"
    if place == "column":
        body["columns"][0] = HOSTILE
        return request, body, "table thead"
    if place == "cell":
        body["rows"][0][0] = HOSTILE
        return request, body, "table tbody"
    if place == "series":
        for row in body["rows"][:3]:
            row[0] = HOSTILE
        return request, body, ".legend"
    if place == "metric":
        body["definitions"]["metrics"] = {HOSTILE: {"expression": HOSTILE, "verified": None}}
        return request, body, "#definitions"
    if place == "receipt":
        body["receipt"] = {"id": HOSTILE, "model": HOSTILE}
        return request, body, "#receipt"
    if place == "dimension":
        request["dimensions"] = [HOSTILE]
        return request, body, "#controls"
    if place in ("refusal-reason", "refusal-context"):
        refusal: RefusalBody = {
            "resolution": "refused",
            "reason": "unknown_field",
            "context": {"field": "x"},
            "receipt": RECEIPT,
        }
        if place == "refusal-reason":
            refusal["reason"] = HOSTILE
        else:
            refusal["context"] = {HOSTILE: HOSTILE}
        return request, refusal, "#refusal"
    raise AssertionError(place)


def assert_inert(host, card, where):
    if card.locator(f"#provenance {where}").count():
        open_provenance(card)
    assert HOSTILE in card.locator(where).first.inner_text()
    for tag in ("img", "script", "a", "iframe"):
        assert card.locator(f"#body {tag}").count() == 0, tag
    host.wait_for_timeout(200)
    assert host.evaluate("window.pwned") is None


@pytest.mark.parametrize(
    "place",
    [
        "question",
        "column",
        "cell",
        "series",
        "metric",
        "receipt",
        "dimension",
        "refusal-reason",
        "refusal-context",
    ],
)
def test_every_server_value_is_shown_as_text_and_runs_nothing(host, place):
    request, body, where = planted(place)
    card = asked(host, request, body)
    assert_inert(host, card, where)


@pytest.mark.parametrize("failure", ["change", "report"])
def test_a_hosts_error_text_is_shown_as_text_and_runs_nothing(host, failure):
    card = asked(host)
    host.evaluate("r => window.replies.push(r)", {"error": {"code": -32603, "message": HOSTILE}})
    if failure == "change":
        card.locator("select#grain").select_option("week")
        where = "#update-error"
    else:
        report(card)
        where = "#report-status"
    card.locator(where).wait_for(timeout=5000)
    card.locator(where, has_text="link").wait_for(timeout=5000)
    assert_inert(host, card, where)


STAMP = "2026-10-01T00:00:00+00:00"


def quarter(rows: list[list[str]]) -> AnswerBody:
    body = classed("additive")
    body["columns"] = ["country", "order_date", "net_revenue"]
    body["rows"] = rows
    return body


def test_a_single_time_point_is_drawn_as_bars_not_an_empty_line(host):
    rows = [["FR", STAMP, "53778.00"], ["DE", STAMP, "64236.50"], ["PL", STAMP, "30536.00"]]
    card = show(host, quarter(rows))
    assert card.locator("#chart svg[data-kind='line']").count() == 0
    assert card.locator("#chart svg[data-kind='bar'] rect[data-row]").count() == len(rows)


def test_rows_keep_the_order_the_server_returned(host):
    body = copy.deepcopy(ANSWER)
    body["rows"] = [body["rows"][i] for i in (7, 2, 11, 0, 5, 9, 1, 4, 10, 3, 6, 8)]
    card = show(host, body)
    shown = [r.locator("td").all_inner_texts() for r in card.locator("table tbody tr").all()]
    served = card.locator("table tbody td.number").evaluate_all("cs => cs.map(c => c.title)")
    assert [row[:2] for row in shown] == [row[:2] for row in body["rows"]]
    assert served == [row[2] for row in body["rows"]]


def test_series_keep_their_colour_whatever_order_rows_arrive_in(host):
    body = copy.deepcopy(ANSWER)
    reordered = copy.deepcopy(ANSWER)
    reordered["rows"] = list(reversed(reordered["rows"]))
    colours = []
    for each in (body, reordered):
        card = show(host, each)
        colours.append(
            card.locator("#chart path[data-series]").evaluate_all(
                "ps => Object.fromEntries(ps.map(p => [p.dataset.series, p.getAttribute("
                "'stroke')]))"
            )
        )
    assert colours[0] == colours[1]


def test_a_midnight_utc_time_shows_as_its_date_and_keeps_the_full_value(host):
    card = show(host, quarter([["FR", STAMP, "53778.00"]]))
    cell = card.locator("table tbody tr").first.locator("td").nth(1)
    assert cell.inner_text() == "2026-10-01"
    assert cell.get_attribute("title") == STAMP


def test_after_a_change_the_card_says_what_it_now_shows(host):
    card = asked(host)
    assert card.locator("#showing").inner_text().startswith("Original answer")
    host.evaluate("r => window.replies.push(r)", answered(SECOND))
    card.locator("select#grain").select_option("quarter")
    wait_receipt(card, SECOND)
    showing = card.locator("#showing").inner_text()
    assert "quarter" in showing and "sales_order.country" in showing


def test_a_body_the_card_cannot_draw_shows_an_error_instead_of_nothing(host):
    card = show(host, {"resolution": "compiled", "columns": ["a"], "rows": "not rows"})
    assert card.locator("[data-state]").get_attribute("data-state") == "error"
    assert "could not show this answer" in card.locator("#error").inner_text()


def test_axis_labels_show_dates_and_leave_out_what_every_bar_shares(host):
    rows = [["FR", STAMP, "53778.00"], ["DE", STAMP, "64236.50"]]
    card = show(host, quarter(rows))
    labels = svg_texts(card.locator("#chart svg[data-kind='bar'] text"))
    assert "DE" in labels and "FR" in labels
    assert not any("T00" in label or "2026" in label for label in labels)
    monthly = quarter(
        [["DE", "2026-10-01T00:00:00+00:00", "1.00"], ["DE", "2026-11-01T00:00:00+00:00", "2.00"]]
    )
    monthly["rows"].append(["FR", "2026-10-01T00:00:00+00:00", "3.00"])
    card = show(host, monthly)
    card.locator("#views button[data-view='stacked']").click()
    ticks = svg_texts(card.locator("#chart svg[data-kind='stacked'] text"))
    assert "2026-10-01" in ticks and not any("T00" in tick for tick in ticks)


def test_a_change_the_server_refuses_keeps_the_answer_and_says_why(host):
    card = asked(host)
    refused = {
        "result": {
            "content": [{"type": "text", "text": "Tool not available for this client."}],
            "isError": True,
        }
    }
    host.evaluate("r => window.replies.push(r)", refused)
    card.locator("select#grain").select_option("quarter")
    card.locator("#update-error").wait_for(timeout=5000)
    assert "Tool not available for this client." in card.locator("#update-error").inner_text()
    assert card.locator("[data-state]").first.get_attribute("data-state") == "answer"
    assert RECEIPT["id"] in card.locator("#receipt").text_content()
    assert card.locator("select#grain").input_value() == "month"
    assert host.evaluate("window.contexts") == []


REFUSED_CHANGE: RefusalBody = {
    "resolution": "refused",
    "reason": "unknown_field",
    "context": {"field": "sales_order.order_month"},
    "sql": None,
    "receipt": SECOND,
}


@pytest.mark.parametrize("is_error", [False, True], ids=["plain-result", "error-result"])
def test_a_refused_change_keeps_the_answer_says_why_and_tells_the_model_nothing(host, is_error):
    card = asked(host)
    reply: Reply = {"result": result(REFUSED_CHANGE, is_error=is_error, receipt=SECOND)}
    host.evaluate("r => window.replies.push(r)", reply)
    card.locator("select#grain").select_option("quarter")
    card.locator("#update-error").wait_for(timeout=5000)
    said = card.locator("#update-error").inner_text()
    assert "unknown_field" in said and "sales_order.order_month" in said
    assert card.locator("[data-state]").first.get_attribute("data-state") == "answer"
    assert RECEIPT["id"] in card.locator("#receipt").text_content()
    assert SECOND["id"] not in card.locator("#receipt").text_content()
    assert card.locator("select#grain").input_value() == "month"
    assert card.locator("button#original").count() == 0
    assert host.evaluate("window.contexts") == []


def test_after_a_refused_change_the_next_change_names_the_answer_on_show(host):
    card = asked(host)
    refused: Reply = {"result": result(REFUSED_CHANGE, receipt=SECOND)}
    host.evaluate("r => window.replies.push(r)", refused)
    card.locator("select#grain").select_option("quarter")
    card.locator("#update-error").wait_for(timeout=5000)
    host.evaluate("r => window.replies.push(r)", answered(THIRD))
    card.locator("select#grain").select_option("year")
    wait_receipt(card, THIRD)
    _, second = host.evaluate("window.calls")
    assert second["arguments"]["parent_receipt"] == RECEIPT["id"]
    assert card.locator("#update-error").count() == 0


def two_metrics() -> AnswerBody:
    body = classed("additive")
    body["operations"]["order_count"] = {
        "additivity": "non_additive",
        "rows_may": ["filter", "sort"],
    }
    body["columns"] = ["country", "order_month", "net_revenue", "order_count"]
    body["rows"] = [
        [country, month, f"{1000 + i * 10 + j}.50", str(70 + i * 3 + j)]
        for i, country in enumerate(COUNTRIES)
        for j, month in enumerate(MONTHS)
    ]
    return body


def test_the_chart_names_the_metric_it_draws(host):
    card = show(host, ANSWER)
    assert "net_revenue" in card.locator("#chart-metric").inner_text()
    assert card.locator("#chart-metric select").count() == 0


def tooltip_values(card) -> list[str]:
    """The served values the chart's tooltip lists at the latest period."""
    card.locator("#chart .chart-figure").focus()
    return card.locator("#chart .chart-tip li b").all_text_contents()


def test_with_two_metrics_the_chart_draws_one_and_offers_the_other(host):
    card = show(host, two_metrics())
    picker = card.locator("#chart-metric select")
    assert picker.input_value() == "net_revenue"
    options = picker.locator("option").evaluate_all("os => os.map(o => o.value)")
    assert options == ["net_revenue", "order_count"]
    assert "1\u202f032.50" in tooltip_values(card)
    assert views(card) == ["lines", "stacked"]
    picker.select_option("order_count")
    values = tooltip_values(card)
    assert "81" in values and "1\u202f032.50" not in values
    assert views(card) == ["lines"]
    assert "order_count" in card.locator("#no-stack").inner_text()
    assert card.locator("table tbody tr").count() == len(COUNTRIES) * len(MONTHS)


def test_the_narrow_host_really_is_narrow(narrow_host):
    card = show(narrow_host, ANSWER)
    width = card.locator("body").evaluate("b => b.ownerDocument.documentElement.clientWidth")
    assert width <= NARROW
