"""How the answer card looks: figures, contrast, theming and the states' styles."""

import copy
import importlib.util
import itertools
import math
import sys
from pathlib import Path
from types import ModuleType
from typing import Literal, NotRequired, TypedDict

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
AnswerBody = card_browser.AnswerBody
RefusalBody = card_browser.RefusalBody
open_provenance = card_browser.open_provenance
show = card_browser.show

pytestmark = pytest.mark.browser

# Pytest finds fixtures by module attribute; these share the card page and host set-up.
browser = card_browser.browser
host = card_browser.host
narrow_host = card_browser.narrow_host

GROUP = "\u202f"
SERIES = 6
Theme = Literal["light", "dark"]
type Rgb = tuple[float, float, float]


class Styles(TypedDict):
    variables: dict[str, str]


class HostContext(TypedDict):
    theme: Theme
    styles: NotRequired[Styles]


# Resolves a computed colour (rgb(), rgba() or color(srgb ...)) to 0-255 channels, and an
# element's backdrop by walking up to the first ancestor with an opaque background.
COLOURS_JS = r"""
(element, probes) => {
  const parse = (text) => {
    const number = "([\\d.e-]+)";
    const srgbForm = `^color\\(srgb ${number} ${number} ${number}(?: / ${number})?\\)$`;
    const srgb = text.match(new RegExp(srgbForm));
    const alphaOf = (match) => (match[4] === undefined ? 1 : Number(match[4]));
    if (srgb) return { rgb: [1, 2, 3].map((i) => Number(srgb[i]) * 255), alpha: alphaOf(srgb) };
    const rgb = text.match(/^rgba?\(([\d.]+), ([\d.]+), ([\d.]+)(?:, ([\d.]+))?\)$/);
    if (!rgb) throw new Error(`unparsed colour ${text}`);
    return { rgb: [1, 2, 3].map((i) => Number(rgb[i])), alpha: alphaOf(rgb) };
  };
  const view = element.ownerDocument.defaultView;
  const backdrop = (node) => {
    for (let at = node; at; at = at.parentElement) {
      const colour = parse(view.getComputedStyle(at).backgroundColor);
      if (colour.alpha === 1) return colour.rgb;
    }
    return [255, 255, 255];
  };
  const out = {};
  for (const [name, [selector, property]] of Object.entries(probes)) {
    const node = element.ownerDocument.querySelector(selector);
    if (!node) throw new Error(`no element ${selector}`);
    out[name] = {
      value: parse(view.getComputedStyle(node)[property]).rgb,
      backdrop: backdrop(property === "backgroundColor" ? node.parentElement : node),
    };
  }
  return out;
}
"""

SERIES_JS = """
(element, count) => {
  const document = element.ownerDocument;
  const out = [];
  for (let i = 0; i < count; i++) {
    const probe = document.createElement("span");
    probe.style.color = `var(--series-${i})`;
    document.body.append(probe);
    out.push(document.defaultView.getComputedStyle(probe).color);
    probe.remove();
  }
  return out;
}
"""

REFUSAL: RefusalBody = {
    "resolution": "refused",
    "reason": "unknown_field",
    "context": {"field": "sales_order.nope"},
    "receipt": RECEIPT,
}


def set_context(host, context: HostContext) -> None:
    host.evaluate(
        """c => document.getElementById('card').contentWindow.postMessage(
            {jsonrpc: '2.0', method: 'ui/notifications/host-context-changed', params: c}, '*')""",
        context,
    )
    host.frame_locator("#card").locator(f"html[data-theme='{context['theme']}']").wait_for(
        state="attached", timeout=5000
    )


def luminance(rgb: Rgb) -> float:
    def channel(value: float) -> float:
        c = value / 255
        return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4

    r, g, b = (channel(v) for v in rgb)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast(a: Rgb, b: Rgb) -> float:
    low, high = sorted((luminance(a), luminance(b)))
    return (high + 0.05) / (low + 0.05)


def rgb_of(text: str) -> Rgb:
    inside = text[text.index("(") + 1 : text.index(")")].replace("srgb", "")
    parts = [float(p) for p in inside.replace(",", " ").split()[:3]]
    scale = 255 if text.startswith("color(") else 1
    return (parts[0] * scale, parts[1] * scale, parts[2] * scale)


def colours(card, probes: dict[str, tuple[str, str]]) -> dict[str, tuple[Rgb, Rgb]]:
    found = card.locator("body").evaluate(COLOURS_JS, probes)
    return {name: (tuple(v["value"]), tuple(v["backdrop"])) for name, v in found.items()}


def in_theme(host, theme: Theme, body):
    card = show(host, body)
    set_context(host, {"theme": theme})
    return card


# --- Digit grouping: formatting only, every served digit kept --------------------------------


def group(host, text: str) -> str:
    return (
        host.frame_locator("#card")
        .locator("body")
        .evaluate("(b, t) => b.ownerDocument.defaultView.groupDigits(t)", text)
    )


@pytest.mark.parametrize(
    ("served", "shown"),
    [
        ("64236.50", f"64{GROUP}236.50"),
        ("1000", f"1{GROUP}000"),
        ("999.999", "999.999"),
        ("0", "0"),
        ("-1234567.891", f"-1{GROUP}234{GROUP}567.891"),
        ("-100", "-100"),
        ("0.123456", "0.123456"),
        ("0001234", f"0{GROUP}001{GROUP}234"),
        (
            "123456789012345678901234567890.123456789",
            f"123{GROUP}456{GROUP}789{GROUP}012{GROUP}345{GROUP}678{GROUP}901{GROUP}234"
            f"{GROUP}567{GROUP}890.123456789",
        ),
    ],
)
def test_grouping_only_adds_separators_to_the_integer_digits(host, served, shown):
    grouped = group(host, served)
    assert grouped == shown
    assert grouped.replace(GROUP, "") == served


@pytest.mark.parametrize(
    "served",
    ["", "abc", "1e6", "+1234", "1,234", "1 234", "12345.", ".5", " 12345", "12345 ", "NaN"]
    + ["-", "--1234", "1234.5.6", "\u0661\u0662\u0663\u0664\u0665", "Infinity", "12345\n"],
)
def test_a_value_that_is_not_a_plain_decimal_is_shown_unchanged(host, served):
    assert group(host, served) == served


def test_measure_cells_are_grouped_keep_the_served_value_and_use_tabular_figures(host):
    body: AnswerBody = copy.deepcopy(ANSWER)
    body["columns"] = ["year", "net_revenue"]
    body["rows"] = [["2026", "64236.50"], ["2027", "-1234567.00"]]
    card = show(host, body)
    first = card.locator("table tbody tr").first.locator("td")
    assert first.all_inner_texts() == ["2026", f"64{GROUP}236.50"]
    assert first.nth(1).get_attribute("title") == "64236.50"
    second = card.locator("table tbody tr").nth(1).locator("td").nth(1)
    assert second.inner_text() == f"-1{GROUP}234{GROUP}567.00"
    numeric = first.nth(1).evaluate("c => getComputedStyle(c).fontVariantNumeric")
    assert "tabular-nums" in numeric


def test_a_measure_too_short_to_group_has_no_redundant_title(host):
    body: AnswerBody = copy.deepcopy(ANSWER)
    body["columns"] = ["country", "net_revenue"]
    body["rows"] = [["DE", "999.50"]]
    card = show(host, body)
    cell = card.locator("table tbody tr").first.locator("td").nth(1)
    assert cell.inner_text() == "999.50"
    assert cell.get_attribute("title") is None


# --- Theme: follows the host, neutral without it, readable in both ----------------------------


def channels(card, selector: str, prop: str) -> Rgb:
    return rgb_of(card.locator(selector).first.evaluate(f"e => getComputedStyle(e).{prop}"))


@pytest.mark.parametrize("theme", ["light", "dark"])
def test_without_host_colours_the_background_is_a_neutral_grey(host, theme):
    card = in_theme(host, theme, ANSWER)
    r, g, b = channels(card, "body", "backgroundColor")
    assert max(r, g, b) - min(r, g, b) <= 6, (r, g, b)


def test_the_background_and_text_follow_the_hosts_style_variables(host):
    card = show(host, ANSWER)
    set_context(
        host,
        {
            "theme": "dark",
            "styles": {
                "variables": {
                    "--color-background-primary": "rgb(38, 38, 36)",
                    "--color-text-primary": "rgb(250, 249, 245)",
                }
            },
        },
    )
    assert channels(card, "body", "backgroundColor") == (38, 38, 36)
    assert channels(card, "body", "color") == (250, 249, 245)


def test_a_host_variable_that_could_load_anything_is_ignored(host):
    card = show(host, ANSWER)
    before = channels(card, "body", "backgroundColor")
    set_context(
        host,
        {
            "theme": "light",
            "styles": {
                "variables": {
                    "--color-background-primary": "url(https://example.invalid/x.png)",
                    "--not-a-host-variable": "red",
                }
            },
        },
    )
    host.wait_for_timeout(200)
    assert channels(card, "body", "backgroundColor") == before
    style = card.locator("html").get_attribute("style") or ""
    assert "url" not in style and "--not-a-host-variable" not in style


TEXT_PAIRS: dict[str, tuple[str, str]] = {
    "body": ("table tbody tr:nth-child(1) td", "color"),
    "definition": ("#definitions dt", "color"),
    "muted": ("#definitions .muted", "color"),
    "header cell": ("table thead th", "color"),
    "striped cell": ("table tbody tr:nth-child(2) td", "color"),
    "receipt": ("#receipt", "color"),
    "warning pill": ("#definitions .badge-warn", "color"),
    "row-limit notice": ("#limit", "color"),
    "sql summary": ("details#sql summary", "color"),
}
EDGE_PAIRS: dict[str, tuple[str, str]] = {
    "table outline": (".scroll", "borderTopColor"),
    "header rule": ("table thead th", "borderBottomColor"),
}


def limited() -> AnswerBody:
    body: AnswerBody = copy.deepcopy(ANSWER)
    body["sql_template"] = body["sql"] + f"\nLIMIT {len(body['rows'])}"
    return body


@pytest.mark.parametrize("theme", ["light", "dark"])
def test_text_meets_aa_and_edges_meet_three_to_one_in_both_themes(host, theme):
    card = in_theme(host, theme, limited())
    found = colours(card, TEXT_PAIRS | EDGE_PAIRS)
    low = {
        name: round(contrast(*found[name]), 2)
        for name in found
        if contrast(*found[name]) < (4.5 if name in TEXT_PAIRS else 3.0)
    }
    assert not low, low


@pytest.mark.parametrize("theme", ["light", "dark"])
@pytest.mark.parametrize("body", [REFUSAL, {"error": "Tool execution failed"}])
def test_refusal_and_error_text_meet_aa_in_both_themes(host, theme, body):
    card = show(host, body, is_error="error" in body)
    set_context(host, {"theme": theme})
    selector = "#refusal" if "error" not in body else "#error"
    value, backdrop = colours(card, {"t": (selector, "color")})["t"]
    assert contrast(value, backdrop) >= 4.5


# Machado, Oliveira and Fernandes (2009) at full severity, applied to linear RGB.
DEFICIENCIES = {
    "deuteranopia": (
        (0.367322, 0.860646, -0.227968),
        (0.280085, 0.672501, 0.047413),
        (-0.011820, 0.042940, 0.968881),
    ),
    "protanopia": (
        (0.152286, 1.052583, -0.204868),
        (0.114503, 0.786281, 0.099216),
        (-0.003882, -0.048116, 1.051998),
    ),
}


def lab(rgb: Rgb, deficiency: str | None) -> tuple[float, float, float]:
    def linear(value: float) -> float:
        c = value / 255
        return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4

    channels_ = [linear(v) for v in rgb]
    if deficiency:
        matrix = DEFICIENCIES[deficiency]
        channels_ = [
            min(1.0, max(0.0, sum(m * c for m, c in zip(row, channels_, strict=True))))
            for row in matrix
        ]
    r, g, b = channels_
    x = (0.4124 * r + 0.3576 * g + 0.1805 * b) / 0.95047
    y = 0.2126 * r + 0.7152 * g + 0.0722 * b
    z = (0.0193 * r + 0.1192 * g + 0.9505 * b) / 1.08883

    def f(t: float) -> float:
        return t ** (1 / 3) if t > 0.008856 else 7.787 * t + 16 / 116

    return (116 * f(y) - 16, 500 * (f(x) - f(y)), 200 * (f(y) - f(z)))


@pytest.mark.parametrize("theme", ["light", "dark"])
def test_series_colours_stand_off_the_panel_and_apart_under_colour_blindness(host, theme):
    card = in_theme(host, theme, ANSWER)
    panel = channels(card, "body", "backgroundColor")
    series = [rgb_of(c) for c in card.locator("body").evaluate(SERIES_JS, SERIES)]
    assert all(contrast(c, panel) >= 3.0 for c in series), [
        round(contrast(c, panel), 2) for c in series
    ]
    for deficiency in (None, *DEFICIENCIES):
        closest = min(
            math.dist(lab(a, deficiency), lab(b, deficiency))
            for a, b in itertools.combinations(series, 2)
        )
        assert closest >= 15, (deficiency, closest)


# --- The states' styles ------------------------------------------------------------------------


@pytest.mark.parametrize("theme", ["light", "dark"])
def test_a_refusal_is_styled_as_information_not_as_a_failure(host, theme):
    card = in_theme(host, theme, REFUSAL)
    refusal = card.locator("#refusal")
    assert "problem" not in (refusal.get_attribute("class") or "")
    refusal_bg = channels(card, "#refusal", "backgroundColor")
    card = show(host, {"error": "Tool execution failed"}, is_error=True)
    error_bg = channels(card, "#error", "backgroundColor")
    assert "problem" in (card.locator("#error").get_attribute("class") or "")
    assert refusal_bg != error_bg
    r, g, b = refusal_bg
    assert not (r > g + 30 and r > b + 30), "a refusal is not painted red"


def test_refusal_labels_are_title_cased_and_keep_the_served_key(host):
    card = show(host, REFUSAL)
    terms = card.locator("#refusal dt")
    assert terms.all_text_contents() == ["Reason", "field"]
    assert terms.nth(1).evaluate("d => getComputedStyle(d, '::first-letter').textTransform") == (
        "uppercase"
    )


def test_an_unverified_metric_carries_a_warning_pill(host):
    body: AnswerBody = copy.deepcopy(ANSWER)
    body["definitions"]["metrics"]["order_count"] = {
        "expression": "COUNT(*)",
        "verified": "2026-11-30",
    }
    card = show(host, body)
    open_provenance(card)
    pills = card.locator("#definitions dt .badge-warn")
    assert pills.all_inner_texts() == ["Not verified"]
    assert "net_revenue" in card.locator("#definitions dt").first.inner_text()
    assert card.locator("#definitions dt").nth(1).locator(".badge-warn").count() == 0


# --- Header, question and footer ---------------------------------------------------------------


def test_the_question_leads_and_the_brand_sits_small_in_the_footer(host):
    host.evaluate(
        "a => window.input(a)",
        {"metrics": ["net_revenue"], "dimensions": ["country"], "question": "Revenue?"},
    )
    card = show(host, ANSWER)
    question = card.locator("#question")
    size = question.evaluate("q => parseFloat(getComputedStyle(q).fontSize)")
    weight = question.evaluate("q => Number(getComputedStyle(q).fontWeight)")
    assert 17 <= size <= 18 and weight >= 600
    assert card.locator(".badge").count() == 0
    assert "Answer" not in card.locator("main").inner_text().split("\n")
    assert card.locator("header .logo").count() == 0
    open_provenance(card)
    logo = card.locator("#receipt .logo")
    assert logo.count() == 1 and logo.is_visible()
    assert logo.evaluate("l => l.getBoundingClientRect().height") <= 12
    first = card.locator("#body > [data-state] > *").first
    assert first.get_attribute("id") == "question"


def test_long_tables_alternate_row_shading(host):
    card = show(host, ANSWER)
    rows = card.locator("table tbody tr")
    odd = channels(card, "table tbody tr:nth-child(1) td", "backgroundColor")
    even = channels(card, "table tbody tr:nth-child(2) td", "backgroundColor")
    assert rows.count() > 2 and odd != even
