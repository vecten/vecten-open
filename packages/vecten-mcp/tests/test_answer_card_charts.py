"""The answer card's charts in a real browser: what they draw, leave out and say."""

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
COUNTRIES = card_browser.COUNTRIES
MONTHS = card_browser.MONTHS
REQUEST = card_browser.REQUEST
Definitions = card_browser.Definitions
MetricRequest = card_browser.MetricRequest
Operation = card_browser.Operation
Receipt = card_browser.Receipt
svg_texts = card_browser.svg_texts
views = card_browser.views

pytestmark = pytest.mark.browser

# The card's fake host and browsers, bound here so pytest finds them as this module's fixtures.
browser = card_browser.browser
host = card_browser.host
narrow_host = card_browser.narrow_host

SEMI: Operation = {
    "additivity": "semi_additive",
    "rows_may": ["filter", "sort", "sum_across_non_time"],
}
ADDITIVE: Operation = {
    "additivity": "additive",
    "rows_may": ["filter", "sort", "sum_across_dimensions"],
}


class TimeInfo(TypedDict):
    column: str
    grain: str
    as_of: NotRequired[str]
    partial_periods: NotRequired[list[str]]


class ChartBody(TypedDict):
    """A compiled answer whose cells may be NULL, as the warehouse returns them."""

    resolution: str
    definitions: Definitions
    operations: dict[str, Operation]
    columns: list[str]
    rows: list[list[str | None]]
    sql: str
    sql_template: str
    receipt: Receipt
    datasets: NotRequired[list[str]]
    time: NotRequired[TimeInfo]


def body(
    rows: list[list[str | None]],
    *,
    columns: tuple[str, ...] = ("country", "order_month", "net_revenue"),
    operation: Operation = ADDITIVE,
) -> ChartBody:
    return {
        "resolution": "compiled",
        "definitions": copy.deepcopy(ANSWER["definitions"]),
        "operations": {"net_revenue": operation},
        "columns": list(columns),
        "rows": rows,
        "sql": ANSWER["sql"],
        "sql_template": ANSWER["sql_template"],
        "receipt": ANSWER["receipt"],
    }


def monthly(operation: Operation = ADDITIVE) -> ChartBody:
    return body([[cell for cell in row] for row in ANSWER["rows"]], operation=operation)


def deliver(host, answer: ChartBody, request: MetricRequest | None = None):
    if request is not None:
        host.evaluate("args => window.input(args)", request)
    result = {
        "content": [{"type": "text", "text": json.dumps(answer)}],
        "structuredContent": answer,
        "isError": False,
    }
    host.evaluate("result => window.deliver(result)", result)
    card = host.frame_locator("#card")
    card.locator("[data-state]").first.wait_for(timeout=5000)
    return card


def series_paths(card) -> dict[str, str]:
    return card.locator("#chart path[data-series]").evaluate_all(
        "ps => Object.fromEntries(ps.map(p => [p.dataset.series, p.getAttribute('d')]))"
    )


def ticks(card) -> list[str]:
    return svg_texts(card.locator("#chart svg text.tick"))


# --- 1. The time column comes from the request -----------------------------------------


def test_without_a_request_a_semi_additive_metric_is_never_stacked(host):
    card = deliver(host, monthly(SEMI))
    assert "stacked" not in views(card)
    assert "time" in card.locator("#no-stack").inner_text()


def test_a_requested_time_column_with_a_null_date_stays_the_axis(host):
    answer = monthly(SEMI)
    answer["rows"].append(["DE", None, "5.00"])
    card = deliver(host, answer, REQUEST)
    assert card.locator("#chart svg[data-kind='line']").count() == 1
    assert sorted(series_paths(card)) == COUNTRIES
    assert views(card) == ["lines", "stacked"]
    assert "1 row not charted: no date" in card.locator("#chart").inner_text()


def test_a_quarter_label_time_column_is_found_by_the_requests_name(host):
    rows: list[list[str | None]] = [
        [country, period, f"{10 + i}.00"]
        for i, country in enumerate(COUNTRIES[:2])
        for period in ("2026-Q3", "2026-Q4")
    ]
    quarterly: MetricRequest = {**REQUEST, "time": {**REQUEST["time"], "grain": "quarter"}}
    card = deliver(host, body(rows, operation=SEMI), quarterly)
    assert card.locator("#chart svg[data-kind='line']").count() == 1
    assert sorted(series_paths(card)) == COUNTRIES[:2]
    assert views(card) == ["lines", "stacked"]


# --- 2. Missing or unreadable numbers are left out -------------------------------------


def test_a_null_or_unreadable_value_is_left_out_of_a_line_not_drawn_as_zero(host):
    answer = monthly()
    answer["rows"][1][2] = None
    answer["rows"][4][2] = "1,234.50"
    card = deliver(host, answer, REQUEST)
    paths = series_paths(card)
    assert all("NaN" not in d for d in paths.values()), paths
    assert paths["DE"].count("M") == 2
    assert "2 values not charted: no number" in card.locator("#chart").inner_text()


def test_a_null_value_gets_no_bar(host):
    rows: list[list[str | None]] = [["DE", "100.00"], ["FR", None], ["NL", "50.00"]]
    card = deliver(host, body(rows, columns=("country", "net_revenue")))
    assert card.locator("#chart svg[data-kind='bar'] rect[data-row]").count() == 2
    assert "1 value not charted: no number" in card.locator("#chart").inner_text()


# --- 3. A missing period breaks the line -----------------------------------------------


def test_a_line_is_broken_where_a_series_has_no_row_for_a_period(host):
    answer = monthly()
    del answer["rows"][1]
    card = deliver(host, answer, REQUEST)
    paths = series_paths(card)
    assert paths["DE"].count("M") == 2
    assert paths["FR"].count("M") == 1


# --- 4. A cut result is not charted ----------------------------------------------------


def test_a_result_cut_at_the_row_limit_draws_no_chart(host):
    answer = monthly()
    answer["rows"] = answer["rows"][:3]
    answer["sql_template"] = answer["sql_template"].replace("LIMIT 1000", "LIMIT 3")
    card = deliver(host, answer)
    assert card.locator("#limit").count() == 1
    assert card.locator("#chart svg").count() == 0
    assert "hidden" in card.locator("#chart-cut").inner_text()
    assert card.locator("table tbody tr").count() == 3


# --- 5. The server's order is kept ------------------------------------------------------

TOP = [["PL", "400.00"], ["DE", "300.00"], ["NL", "200.00"], ["FR", "100.00"]]


def test_bars_and_table_keep_the_servers_row_order(host):
    rows: list[list[str | None]] = [[country, value] for country, value in TOP]
    card = deliver(host, body(rows, columns=("country", "net_revenue")))
    assert ticks(card) == [country for country, _ in TOP]
    table = [r.locator("td").first.inner_text() for r in card.locator("table tbody tr").all()]
    assert table == [country for country, _ in TOP]


def test_a_line_orders_its_axis_by_time_whatever_the_row_order(host):
    answer = monthly()
    answer["rows"].reverse()
    card = deliver(host, answer)
    # Month starts read as months; the order is still time order.
    assert ticks(card) == ["Oct 2026", "Nov 2026", "Dec 2026"]


# --- 6. No more series than colours ----------------------------------------------------


def test_more_series_than_colours_draws_no_line_chart(host):
    countries = ["AT", "BE", "CZ", "DE", "ES", "FR", "IT"]
    rows: list[list[str | None]] = [[c, m, "1.00"] for c in countries for m in MONTHS]
    card = deliver(host, body(rows))
    assert card.locator("#chart svg").count() == 0
    assert "too many series" in card.locator("#chart-crowded").inner_text().lower()


# --- 7. Bars hang from a drawn, labelled zero ------------------------------------------


def zero_line(card, kind: str) -> float:
    return float(card.locator(f"#chart svg[data-kind='{kind}'] line.zero").get_attribute("y1"))


def test_negative_bars_hang_from_a_labelled_zero_line(host):
    rows: list[list[str | None]] = [["DE", "100.00"], ["FR", "-50.00"]]
    card = deliver(host, body(rows, columns=("country", "net_revenue")))
    negative = card.locator("#chart rect[data-row='1']")
    assert float(negative.get_attribute("y")) == pytest.approx(zero_line(card, "bar"), abs=0.2)
    assert "0" in svg_texts(card.locator("#chart svg text"))


def test_negative_stack_segments_hang_from_a_labelled_zero_line(host):
    rows: list[list[str | None]] = [
        ["DE", "2026-10-01", "100.00"],
        ["FR", "2026-10-01", "-50.00"],
        ["DE", "2026-11-01", "80.00"],
        ["FR", "2026-11-01", "-20.00"],
    ]
    card = deliver(host, body(rows), REQUEST)
    card.locator("#views button[data-view='stacked']").click()
    negative = card.locator("#chart rect[data-row='1']")
    assert float(negative.get_attribute("y")) == pytest.approx(zero_line(card, "stacked"), abs=0.2)
    assert "0" in svg_texts(card.locator("#chart svg text"))


def test_zero_is_written_only_as_an_axis_tick_when_nothing_is_negative(host):
    rows: list[list[str | None]] = [[country, value] for country, value in TOP]
    card = deliver(host, body(rows, columns=("country", "net_revenue")))
    assert "0" not in svg_texts(card.locator("#chart svg text:not(.y-tick)"))
    assert svg_texts(card.locator("#chart svg text.y-tick"))[0] == "0"


# --- 8. The scale says where it starts; bars carry their own values ----------------------


def test_a_line_scale_that_does_not_start_at_zero_says_so(host):
    card = deliver(host, monthly(), REQUEST)
    assert "Scale does not start at 0" in card.locator("#chart-scale").inner_text()


def test_a_line_scale_from_zero_says_nothing(host):
    rows: list[list[str | None]] = [
        ["DE", m, v] for m, v in zip(MONTHS, ("0", "5.00", "9.00"), strict=True)
    ]
    card = deliver(host, body(rows), REQUEST)
    assert card.locator("#chart-scale").count() == 0


def test_each_bar_is_labelled_with_its_own_served_value(host):
    rows: list[list[str | None]] = [[country, value] for country, value in TOP]
    card = deliver(host, body(rows, columns=("country", "net_revenue")))
    values = svg_texts(card.locator("#chart svg text.value"))
    assert values == [value for _, value in TOP]


# --- 9. Text stays its true size at any width ------------------------------------------

FONT_SIZE = "t => parseFloat(getComputedStyle(t).fontSize) * t.ownerSVGElement.getScreenCTM().a"


@pytest.mark.parametrize("width", [card_browser.WIDE, card_browser.NARROW])
def test_chart_text_renders_at_a_readable_size(browser, width):
    page = card_browser.opened(browser, width)
    try:
        card = deliver(page, monthly(), REQUEST)
        size = card.locator("#chart svg text.tick").first.evaluate(FONT_SIZE)
    finally:
        page.close()
    assert 10 <= size <= 13, size


# --- 10. Labels do not collide ----------------------------------------------------------

SPANS = "ts => ts.map(t => { const r = t.getBoundingClientRect(); return [r.left, r.right]; })"


def test_line_axis_labels_are_thinned_so_none_overlap(narrow_host):
    months = [f"{year}-{month:02d}-01" for year in (2024, 2025, 2026) for month in range(1, 13)]
    rows: list[list[str | None]] = [["DE", m, f"{i}.00"] for i, m in enumerate(months)]
    card = deliver(narrow_host, body(rows), REQUEST)
    labels = ticks(card)
    assert labels[0] == "Jan 2024" and labels[-1] == "Dec 2026"
    assert len(labels) < len(months)
    spans = card.locator("#chart svg text.tick").evaluate_all(SPANS)
    assert all(a[1] <= b[0] for a, b in zip(spans, spans[1:], strict=False)), spans


def test_a_long_bar_label_is_cut_with_an_ellipsis_and_keeps_its_full_text(narrow_host):
    long = "Supercalifragilistic Holdings GmbH & Co. KG"
    rows: list[list[str | None]] = [[long, "1.00"]] + [[c, "2.00"] for c in COUNTRIES]
    card = deliver(narrow_host, body(rows, columns=("country", "net_revenue")))
    first = card.locator("#chart svg text.tick").first
    assert first.text_content().endswith("…")
    assert card.locator("#chart svg title", has_text=long).count() >= 1


def test_month_grain_dates_show_as_month_and_year(host):
    card = deliver(host, monthly(), REQUEST)
    assert ticks(card) == ["Oct 2026", "Nov 2026", "Dec 2026"]


# --- 11. Lines are named where they end ------------------------------------------------


def test_each_line_is_named_at_its_end(host):
    card = deliver(host, monthly(), REQUEST)
    names = svg_texts(card.locator("#chart svg text.series-label"))
    assert sorted(names) == COUNTRIES
