"""Where the answer card puts things: the view switch, the chart's title and the provenance."""

import importlib.util
import sys
from pathlib import Path
from types import ModuleType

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
RECEIPT = card_browser.RECEIPT
asked = card_browser.asked
show = card_browser.show
two_metrics = card_browser.two_metrics
_metadata = _sibling("metadata")
PresentedBody = _metadata.PresentedBody
deliver = _metadata.deliver
presented = _metadata.presented

pytestmark = pytest.mark.browser

# The card's fake host and browsers, bound here so pytest finds them as this module's fixtures.
browser = card_browser.browser
host = card_browser.host
narrow_host = card_browser.narrow_host


def labelled() -> PresentedBody:
    return presented(
        column_info={
            "country": {"kind": "dimension", "label": "Country"},
            "order_month": {"kind": "time_dimension", "label": "Month"},
            "net_revenue": {"kind": "metric", "label": "Net revenue", "unit": "EUR"},
        },
        time={"column": "order_month", "grain": "month"},
    )


def top(card, selector: str) -> float:
    return card.locator(selector).first.evaluate("e => e.getBoundingClientRect().top")


def box(card, selector: str) -> dict[str, float]:
    return card.locator(selector).first.evaluate(
        "e => { const r = e.getBoundingClientRect();"
        " return {x: r.x, y: r.y, width: r.width, height: r.height}; }"
    )


def offered(card) -> list[str]:
    return card.locator("#views button").evaluate_all("bs => bs.map(b => b.dataset.view)")


def pressed(card) -> list[str]:
    return card.locator("#views button[aria-pressed='true']").evaluate_all(
        "bs => bs.map(b => b.dataset.view)"
    )


# --- Provenance behind one disclosure ---------------------------------------------------------


def test_provenance_sits_closed_behind_one_disclosure_after_the_chart(host):
    card = asked(host)
    provenance = card.locator("details#provenance")
    assert provenance.get_attribute("open") is None
    assert provenance.locator("> summary").inner_text() == "How this was answered"
    for inside in ("#definitions", "details#sql", "#receipt"):
        assert provenance.locator(inside).count() == 1, inside
        assert not card.locator(inside).is_visible(), inside
    assert top(card, "#chart") < top(card, "#provenance") < top(card, "#report-area")


def test_opening_the_disclosure_shows_the_receipt_definitions_and_used_query(host):
    card = show(host, ANSWER)
    card.locator("#provenance > summary").click()
    receipt = card.locator("#receipt")
    assert receipt.is_visible()
    assert RECEIPT["id"] in receipt.inner_text() and RECEIPT["model"] in receipt.inner_text()
    assert card.locator("#receipt .logo").is_visible()
    assert card.locator("#definitions").is_visible()
    sql = card.locator("details#sql")
    assert sql.locator("summary").inner_text() == "Used query"
    assert sql.get_attribute("open") is None
    sql.locator("summary").click()
    assert card.locator("details#sql .query-kind").inner_text() == "SQL"
    assert "SELECT country" in card.locator("details#sql pre").inner_text()


def test_report_a_wrong_answer_stays_reachable_under_the_disclosure(host):
    card = show(host, ANSWER)
    assert card.locator("#report-open").is_visible()
    assert top(card, "#provenance") < top(card, "#report-open")


# --- View switch: chart views and Table -------------------------------------------------------


def test_the_switch_sits_right_of_the_title_offering_chart_views_and_table_chart_first(host):
    card = deliver(host, labelled())
    switch = card.locator("#views")
    assert switch.get_attribute("role") == "group"
    assert switch.get_attribute("aria-label")
    assert offered(card) == ["lines", "stacked", "table"]
    assert pressed(card) == ["lines"]
    assert card.locator("#chart svg[data-kind='line']").is_visible()
    assert not card.locator("table").is_visible()
    title, switch_box = box(card, "#chart-title"), box(card, "#views")
    assert switch_box["x"] >= title["x"] + title["width"]
    assert abs(switch_box["y"] - title["y"]) < title["height"]
    assert switch_box["y"] < box(card, "#chart svg")["y"]


def test_the_table_view_shows_every_row_in_place_of_the_chart(host):
    card = deliver(host, labelled())
    card.locator("#views button[data-view='table']").click()
    assert pressed(card) == ["table"]
    assert card.locator("table").is_visible()
    assert card.locator("table tbody tr").count() == len(ANSWER["rows"])
    assert card.locator("#chart svg:visible").count() == 0
    card.locator("#views button[data-view='lines']").click()
    assert card.locator("#chart svg[data-kind='line']").is_visible()
    assert not card.locator("table").is_visible()


def test_the_switch_works_from_the_keyboard(host):
    card = deliver(host, labelled())
    card.locator("#views button[data-view='lines']").focus()
    focused = "b => b.ownerDocument.activeElement.dataset.view"
    # WebKit, like Safari, moves focus to buttons with Option+Tab; plain Tab skips them.
    tab = "Alt+Tab" if host.context.browser.browser_type.name == "webkit" else "Tab"
    host.keyboard.press(tab)
    host.keyboard.press(tab)
    assert card.locator("body").evaluate(focused) == "table"
    host.keyboard.press("Enter")
    assert pressed(card) == ["table"]
    assert card.locator("body").evaluate(focused) == "table"
    host.keyboard.press(f"Shift+{tab}")
    host.keyboard.press("Space")
    assert pressed(card) == ["stacked"]
    assert card.locator("#chart svg[data-kind='stacked']").is_visible()


def test_switch_buttons_are_at_least_24_pixels_square(host):
    card = deliver(host, labelled())
    sizes = card.locator("#views button").evaluate_all(
        "bs => bs.map(b => { const r = b.getBoundingClientRect(); return [r.width, r.height]; })"
    )
    assert all(w >= 24 and h >= 24 for w, h in sizes), sizes


def cut() -> PresentedBody:
    body = labelled()
    body["sql_template"] = body["sql"] + f"\nLIMIT {len(body['rows'])}"
    return body


def crowded() -> PresentedBody:
    body = labelled()
    countries = [f"C{i}" for i in range(7)]
    body["rows"] = [[c, m, "1.00"] for c in countries for m in ("2026-10-01", "2026-11-01")]
    return body


def no_numbers() -> PresentedBody:
    body = labelled()
    body["columns"] = ["country", "net_revenue"]
    body["rows"] = [["DE", "n/a"], ["FR", "n/a"]]
    return body


@pytest.mark.parametrize(
    ("body", "note"),
    [(cut, "#chart-cut"), (crowded, "#chart-crowded"), (no_numbers, "#chart-gaps")],
)
def test_without_a_chart_the_table_is_on_and_the_switch_says_why(host, body, note):
    card = deliver(host, body())
    assert pressed(card) == ["table"]
    assert card.locator("table").is_visible()
    chart_button = card.locator("#views button").first
    assert chart_button.is_disabled()
    reason = card.locator(note)
    assert reason.is_visible()
    assert chart_button.get_attribute("aria-describedby") == note.removeprefix("#")
    assert card.locator("#chart svg").count() == 0


# --- Chart title ------------------------------------------------------------------------------


def test_the_chart_title_names_metric_and_split_with_the_servers_labels(host):
    card = deliver(host, labelled())
    title = card.locator("#chart-title")
    assert title.inner_text() == "Net revenue (EUR) by Country"
    assert title.evaluate("t => getComputedStyle(t).textAlign") in ("left", "start")
    size = title.evaluate("t => parseFloat(getComputedStyle(t).fontSize)")
    weight = title.evaluate("t => Number(getComputedStyle(t).fontWeight)")
    assert size >= 15 and weight >= 600
    subtitle = card.locator("#chart-subtitle")
    assert subtitle.inner_text() == "Month: Oct 2026 – Dec 2026 · month grain"
    assert top(card, "#chart-title") < top(card, "#chart-subtitle") < top(card, "#chart svg")


def test_with_several_metrics_the_picker_sits_in_the_title(host):
    card = show(host, two_metrics())
    assert card.locator("#chart-title select#chart-metric-picker").count() == 1
    picker = card.locator("#chart-title select")
    assert picker.get_attribute("aria-label")
    picker.select_option("order_count")
    assert offered(card) == ["lines", "table"]
    assert pressed(card) == ["lines"]


def test_in_a_narrow_host_the_switch_wraps_under_the_title_without_sideways_scroll(narrow_host):
    card = deliver(narrow_host, labelled())
    overflow = card.locator("html").evaluate(
        "h => h.scrollWidth - h.ownerDocument.documentElement.clientWidth"
    )
    assert overflow <= 0
    assert card.locator("#views").is_visible() and card.locator("#chart-title").is_visible()
    title, switch_box = box(card, "#chart-title"), box(card, "#views")
    assert switch_box["y"] >= title["y"] + title["height"]
