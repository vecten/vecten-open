"""The answer card's chart axes, gridlines, keys and tooltips in a real browser."""

import importlib.util
import itertools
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
COUNTRIES = card_browser.COUNTRIES
MONTHS = card_browser.MONTHS
REQUEST = card_browser.REQUEST
svg_texts = card_browser.svg_texts
_charts = _sibling("charts")
ChartBody = _charts.ChartBody
body = _charts.body
deliver = _charts.deliver
_visual = _sibling("visual")
Theme = _visual.Theme
colours = _visual.colours
contrast = _visual.contrast
set_context = _visual.set_context

pytestmark = pytest.mark.browser

# The card's fake host and browsers, bound here so pytest finds them as this module's fixtures.
browser = card_browser.browser
host = card_browser.host
narrow_host = card_browser.narrow_host

GROUP = " "
NAMES = ["Austria", "Belgium", "Czechia", "Denmark", "Estonia", "Finland"]
TICKS = "#chart svg g.y-axis text.y-tick"
TIP = "#chart .chart-tip"
FIGURE = "#chart .chart-figure"


def series_rows(values: dict[str, list[str]]) -> list[list[str | None]]:
    return [
        [name, month, value[j]] for name, value in values.items() for j, month in enumerate(MONTHS)
    ]


def y_ticks(card) -> list[str]:
    return svg_texts(card.locator(TICKS))


def partial(rows: list[list[str | None]]) -> ChartBody:
    answer: ChartBody = {**body(rows)}
    answer["time"] = {
        "column": "order_month",
        "grain": "month",
        "as_of": "2026-12-12T09:30:00+00:00",
        "partial_periods": ["2026-12-01"],
    }
    return answer


def tip_rows(card) -> list[str]:
    return card.locator(f"{TIP} li").evaluate_all("ls => ls.map(l => l.textContent.trim())")


def tip_header(card) -> str:
    return card.locator(f"{TIP} .chart-tip-period").text_content() or ""


def grouped(served: str) -> str:
    integer, _, fraction = served.partition(".")
    groups = [integer[max(0, end - 3) : end] for end in range(len(integer), 0, -3)]
    return GROUP.join(reversed(groups)) + (f".{fraction}" if fraction else "")


def hover_period(host, card, label: str) -> None:
    """Moves the mouse to the period whose axis label is `label`, mid-height in the plot."""
    svg = card.locator("#chart svg").first
    at = card.locator("#chart svg text.tick", has_text=label).first.get_attribute("x")
    box = svg.bounding_box()
    assert at is not None and box is not None
    scale = box["width"] / svg.evaluate("s => s.viewBox.baseVal.width")
    host.mouse.move(box["x"] + float(at) * scale, box["y"] + box["height"] / 2)


# --- 1. Ticks are round numbers, and lines start at 0 when that stays readable -----------


def test_y_ticks_are_round_steps_that_include_zero_when_in_range(host):
    rows: list[list[str | None]] = [
        ["DE", m, v] for m, v in zip(MONTHS, ("0", "5.00", "9.00"), strict=True)
    ]
    card = deliver(host, body(rows), REQUEST)
    assert y_ticks(card) == ["0", "2", "4", "6", "8", "10"]


def test_a_wide_line_range_starts_at_zero_with_thousands_as_k(host):
    values = {"DE": ["11597.00", "22213.50", "30426.00"], "FR": ["6331.00", "17137.00", "26054.00"]}
    card = deliver(host, body(series_rows(values)), REQUEST)
    assert y_ticks(card) == ["0", "10k", "20k", "30k", "40k"]
    assert card.locator("#chart-scale").count() == 0


def test_a_two_percent_move_zooms_and_says_the_scale_does_not_start_at_zero(host):
    values = {
        "DE": ["49600.00", "50100.00", "50550.00"],
        "FR": ["49800.00", "50300.00", "50600.00"],
    }
    card = deliver(host, body(series_rows(values)), REQUEST)
    ticks = y_ticks(card)
    assert "0" not in ticks
    assert ticks[0] == "49k" and ticks[-1] == "51k", ticks
    assert all(t.endswith("k") for t in ticks), ticks
    assert "Scale does not start at 0" in card.locator("#chart-scale").inner_text()


def test_bars_always_start_at_zero_even_for_a_narrow_range(host):
    rows: list[list[str | None]] = [["DE", "50550.00"], ["FR", "49600.00"]]
    card = deliver(host, body(rows, columns=("country", "net_revenue")))
    assert y_ticks(card)[0] == "0"
    assert card.locator("#chart svg line.zero").count() == 1


# --- 2. Gridlines: faint, across the whole plot, one per tick -----------------------------


@pytest.mark.parametrize("theme", ["light", "dark"])
def test_gridlines_are_faint_and_the_zero_line_stands_out(host, theme: Theme):
    rows: list[list[str | None]] = [["DE", "100.00"], ["FR", "-50.00"]]
    card = deliver(host, body(rows, columns=("country", "net_revenue")))
    set_context(host, {"theme": theme})
    found = colours(
        card, {"grid": ("#chart line.grid", "stroke"), "zero": ("#chart line.zero", "stroke")}
    )
    grid, panel = found["grid"]
    assert 1.1 <= contrast(grid, panel) <= 1.8, contrast(grid, panel)
    zero, panel = found["zero"]
    assert contrast(zero, panel) >= 3.0, contrast(zero, panel)


def test_one_gridline_spans_the_plot_at_each_tick(host):
    card = deliver(host, body(series_rows({"DE": ["0", "5.00", "9.00"]})), REQUEST)
    lines = card.locator("#chart svg line.grid, #chart svg line.zero").evaluate_all(
        "ls => ls.map(l => [Number(l.getAttribute('x1')), Number(l.getAttribute('x2'))])"
    )
    assert len(lines) == len(y_ticks(card))
    path = card.locator("#chart path[data-series]").first.get_attribute("d") or ""
    xs = [float(point.split(",")[0]) for point in path.replace("M", " ").replace("L", " ").split()]
    assert all(x1 <= min(xs) + 0.1 and x2 >= max(xs) - 0.1 for x1, x2 in lines), (lines, xs)


def test_axis_ticks_are_marked_as_axis_and_kept_apart_from_data_labels(host):
    rows: list[list[str | None]] = [["DE", "64236.50"], ["FR", "53778.00"]]
    card = deliver(host, body(rows, columns=("country", "net_revenue")))
    axis = card.locator("#chart svg g.y-axis")
    assert axis.get_attribute("aria-hidden") == "true"
    assert card.locator("#chart svg text.y-tick").count() == card.locator(TICKS).count()
    assert card.locator("#chart svg text.value.y-tick").count() == 0


# --- 3. The tooltip lists every series' served value at one period -----------------------


def test_hovering_a_period_lists_every_series_with_its_served_value(host):
    card = deliver(host, body([list(row) for row in ANSWER["rows"]]), REQUEST)
    hover_period(host, card, "Nov 2026")
    card.locator(TIP).wait_for(state="visible", timeout=5000)
    assert tip_header(card) == "Nov 2026"
    served = {row[0]: row[2] for row in ANSWER["rows"] if row[1] == "2026-11-01"}
    expected = sorted(served, key=lambda name: float(served[name]), reverse=True)
    assert tip_rows(card) == [f"{grouped(served[name])} {name}" for name in expected]
    assert card.locator("#chart svg .crosshair").is_visible()


def test_the_keyboard_steps_through_periods_and_escape_hides_the_tooltip(host):
    card = deliver(host, body([list(row) for row in ANSWER["rows"]]), REQUEST)
    figure = card.locator(FIGURE)
    assert figure.get_attribute("tabindex") == "0"
    label = figure.get_attribute("aria-label") or ""
    assert "net_revenue" in label and "arrow keys" in label.lower()
    figure.focus()
    card.locator(TIP).wait_for(state="visible", timeout=5000)
    assert tip_header(card) == "Dec 2026"
    figure.press("ArrowLeft")
    assert tip_header(card) == "Nov 2026"
    figure.press("Home")
    assert tip_header(card) == "Oct 2026"
    assert len(tip_rows(card)) == len(COUNTRIES)
    figure.press("End")
    assert tip_header(card) == "Dec 2026"
    figure.press("Escape")
    card.locator(TIP).wait_for(state="hidden", timeout=5000)


def test_a_tap_shows_the_tooltip(host):
    card = deliver(host, body([list(row) for row in ANSWER["rows"]]), REQUEST)
    card.locator("#chart svg").first.evaluate(
        """svg => {
          const r = svg.getBoundingClientRect();
          svg.dispatchEvent(new PointerEvent('pointerdown', {bubbles: true, pointerType: 'touch',
            clientX: r.left + 2, clientY: r.top + r.height / 2}));
        }"""
    )
    card.locator(TIP).wait_for(state="visible", timeout=5000)
    assert tip_header(card) == "Oct 2026"
    card.locator("table").first.dispatch_event("pointerdown")
    card.locator(TIP).wait_for(state="hidden", timeout=5000)


def test_the_tooltip_stays_inside_the_frame(narrow_host):
    six = {
        name: [f"{1000 + i}.00", f"{1100 + i}.00", f"{1200 + i}.00"] for i, name in enumerate(NAMES)
    }
    card = deliver(narrow_host, body(series_rows(six)), REQUEST)
    hover_period(narrow_host, card, "Dec 2026")
    tip = card.locator(TIP)
    tip.wait_for(state="visible", timeout=5000)
    inside = tip.evaluate(
        "t => { const r = t.getBoundingClientRect();"
        " return r.left >= 0 && r.right <= t.ownerDocument.documentElement.clientWidth; }"
    )
    assert inside


def test_hovering_a_bar_shows_its_label_and_served_value(host):
    rows: list[list[str | None]] = [["DE", "64236.50"], ["FR", "53778.00"]]
    card = deliver(host, body(rows, columns=("country", "net_revenue")))
    card.locator("#chart rect[data-row='1']").hover()
    card.locator(TIP).wait_for(state="visible", timeout=5000)
    assert tip_header(card) == "FR"
    assert tip_rows(card) == [f"53{GROUP}778.00 net_revenue"]


def test_hovering_a_stack_lists_its_segments_top_down(host):
    card = deliver(host, body([list(row) for row in ANSWER["rows"]]), REQUEST)
    card.locator("#views button[data-view='stacked']").click()
    card.locator("#chart svg[data-kind='stacked'] rect[data-row='1']").hover()
    card.locator(TIP).wait_for(state="visible", timeout=5000)
    assert tip_header(card) == "Nov 2026"
    names = [row.rsplit(" ", 1)[1] for row in tip_rows(card)]
    assert names == COUNTRIES


# --- 4. Partial periods are drawn as partial ----------------------------------------------


def test_a_partial_period_is_dashed_and_named_partial(host):
    card = deliver(host, partial([list(row) for row in ANSWER["rows"]]), REQUEST)
    dashed = card.locator("#chart svg path.partial")
    assert dashed.count() == len(COUNTRIES)
    assert all(d.get_attribute("stroke-dasharray") for d in dashed.all())
    assert "Dec 2026*" in svg_texts(card.locator("#chart svg text.tick"))
    card.locator(FIGURE).focus()
    assert "partial" in tip_header(card)
    card.locator(FIGURE).press("ArrowLeft")
    assert "partial" not in tip_header(card)


def test_a_partial_period_is_outlined_in_a_stack(host):
    card = deliver(host, partial([list(row) for row in ANSWER["rows"]]), REQUEST)
    card.locator("#views button[data-view='stacked']").click()
    marked = card.locator("#chart svg[data-kind='stacked'] rect[data-partial]")
    assert marked.count() == len(COUNTRIES)


# --- 5. Series are named without overlap, and never by colour alone ----------------------

BOXES = """els => els.map(e => { const r = e.getBoundingClientRect();
  return [r.left, r.top, r.right, r.bottom]; })"""


def overlapping(boxes: list[list[float]]) -> list[tuple[list[float], list[float]]]:
    return [
        (a, b)
        for a, b in itertools.combinations(boxes, 2)
        if a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]
    ]


@pytest.mark.parametrize("count", [2, 4, 6])
@pytest.mark.parametrize("width", [card_browser.WIDE, card_browser.NARROW])
def test_every_series_is_named_without_overlap(browser, width: int, count: int):
    names = NAMES[:count]
    values = {name: ["1000.00", "1000.00", "1000.00"] for name in names}
    page = card_browser.opened(browser, width)
    try:
        card = deliver(page, body(series_rows(values)), REQUEST)
        labels = card.locator("#chart svg text.series-label, #chart .legend .legend-item")
        shown = labels.evaluate_all("ls => ls.map(l => l.textContent.trim())")
        boxes = labels.evaluate_all(BOXES)
        right = card.locator("body").evaluate("b => b.ownerDocument.documentElement.clientWidth")
    finally:
        page.close()
    assert sorted(shown) == names
    assert overlapping(boxes) == []
    assert all(box[2] <= right for box in boxes), boxes


def test_a_key_mirrors_the_mark_and_follows_the_stack_order(host):
    card = deliver(host, body([list(row) for row in ANSWER["rows"]]), REQUEST)
    card.locator("#views button[data-view='stacked']").click()
    items = card.locator("#chart .legend .legend-item")
    assert items.evaluate_all("is => is.map(i => i.textContent.trim())") == COUNTRIES
    assert items.evaluate_all("is => is.map(i => i.dataset.mark)") == ["bar"] * len(COUNTRIES)


def stacked_tops(card) -> dict[str, float]:
    """Each series' top edge in a stack, by series name; every period holds the same values."""
    return card.locator("#chart svg[data-kind='stacked'] rect").evaluate_all(
        "rs => Object.fromEntries(rs.map(r => [r.dataset.series, Number(r.getAttribute('y'))]))"
    )


def test_a_stack_puts_the_largest_served_total_at_the_bottom(host):
    totals = {"app": "100.00", "store": "200.00", "web": "300.00"}
    card = deliver(host, body(series_rows({k: [v, v, v] for k, v in totals.items()})), REQUEST)
    card.locator("#views button[data-view='stacked']").click()
    tops = stacked_tops(card)
    assert tops["web"] > tops["store"] > tops["app"]
    items = card.locator("#chart .legend .legend-item")
    assert items.evaluate_all("is => is.map(i => i.textContent.trim())") == ["app", "store", "web"]


def test_a_series_keeps_its_colour_when_its_place_in_the_stack_changes(host):
    def fills(values: dict[str, str]) -> dict[str, str]:
        rows = series_rows({k: [v, v, v] for k, v in values.items()})
        card = deliver(host, body(rows), REQUEST)
        card.locator("#views button[data-view='stacked']").click()
        return card.locator("#chart svg[data-kind='stacked'] rect").evaluate_all(
            "rs => Object.fromEntries(rs.map(r => [r.dataset.series, r.getAttribute('fill')]))"
        )

    before = fills({"app": "100.00", "web": "300.00"})
    after = fills({"app": "300.00", "web": "100.00"})
    assert before == after


def test_six_lines_get_a_key_ordered_like_their_ends(host):
    six = {
        name: [f"{1000 + i}.00", f"{1100 + i}.00", f"{1200 + i}.00"] for i, name in enumerate(NAMES)
    }
    card = deliver(host, body(series_rows(six)), REQUEST)
    items = card.locator("#chart .legend .legend-item")
    assert items.evaluate_all("is => is.map(i => i.textContent.trim())") == list(reversed(NAMES))
    assert items.evaluate_all("is => is.map(i => i.dataset.mark)") == ["line"] * len(NAMES)
    assert card.locator("#chart svg text.series-label").count() == 0


def test_end_labels_moved_apart_get_a_leader_line(host):
    values = {name: ["1000.00", "1000.00", "1000.00"] for name in NAMES[:3]}
    card = deliver(host, body(series_rows(values)), REQUEST)
    assert card.locator("#chart svg text.series-label").count() == 3
    assert card.locator("#chart svg line.leader").count() >= 2
