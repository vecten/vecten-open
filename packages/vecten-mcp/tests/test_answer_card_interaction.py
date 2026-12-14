"""How the answer card behaves while the person changes it: focus, announcements, waits."""

import importlib.util
import json
import sys
from pathlib import Path
from types import ModuleType
from typing import TypedDict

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


card_page = _sibling("browser")
CARD = card_page.CARD
HOST = card_page.HOST
NARROW = card_page.NARROW
RECEIPT = card_page.RECEIPT
REFUSED_CHANGE = card_page.REFUSED_CHANGE
REPORT_ID = card_page.REPORT_ID
REQUEST = card_page.REQUEST
SECOND = card_page.SECOND
THIRD = card_page.THIRD
TextBlock = card_page.TextBlock
answered = card_page.answered
asked = card_page.asked
report = card_page.report
result = card_page.result
wait_receipt = card_page.wait_receipt

pytestmark = pytest.mark.browser

# pytest finds a fixture by its name in the test's module.
browser = card_page.browser
host = card_page.host
narrow_host = card_page.narrow_host

TIMEOUT_MS = 30_000
SECOND_REPORT_ID = "01JF5SECONDREPORTABCDEFGH0"


class ReportResult(TypedDict):
    content: list[TextBlock]


class ReportReply(TypedDict):
    result: ReportResult


def accepted(report_id: str) -> ReportReply:
    return {"result": {"content": [{"type": "text", "text": json.dumps({"id": report_id})}]}}


CONTEXT_STORED = "id: message.id, result: {}}"
CONTEXT_REFUSED = 'id: message.id, error: {code: -32603, message: "context refused"}}'
assert HOST.count(CONTEXT_STORED) == 1, "the fake host's reply to ui/update-model-context moved"
# The same fake host, but it answers ui/update-model-context with an error.
REFUSING_HOST = HOST.replace(CONTEXT_STORED, CONTEXT_REFUSED)


def opened(browser, html: str, *, clocked: bool = False):
    page = browser.new_page()
    if clocked:
        page.clock.install()
    page.set_content(html)
    page.evaluate("html => { document.getElementById('card').srcdoc = html; }", CARD)
    page.wait_for_function(
        "window.sent.some(m => m.method === 'ui/notifications/initialized')", timeout=5000
    )
    return page


@pytest.fixture
def clocked_host(browser):
    """A host whose clock the test moves, so a call that is never answered times out."""
    page = opened(browser, HOST, clocked=True)
    yield page
    page.close()


@pytest.fixture
def refusing_host(browser):
    page = opened(browser, REFUSING_HOST)
    yield page
    page.close()


def focused(locator) -> bool:
    return locator.evaluate("node => node.ownerDocument.activeElement === node")


def changed_to_quarter(host):
    card = asked(host)
    host.evaluate("r => window.replies.push(r)", answered(SECOND))
    card.locator("select#grain").select_option("quarter")
    wait_receipt(card, SECOND)
    return card


def test_after_a_change_focus_lands_on_the_status_line(host):
    card = changed_to_quarter(host)
    showing = card.locator("#showing")
    assert showing.get_attribute("tabindex") == "-1"
    assert focused(showing)


def test_after_a_failed_change_focus_lands_on_the_error(host):
    card = asked(host)
    host.evaluate("r => window.replies.push(r)", {"result": result(REFUSED_CHANGE)})
    card.locator("select#grain").select_option("quarter")
    error = card.locator("#update-error")
    error.wait_for(timeout=5000)
    assert error.get_attribute("role") == "alert"
    assert focused(error)


def test_opening_the_report_form_focuses_its_first_field(host):
    card = asked(host)
    card.locator("button#report-open").click()
    assert focused(card.locator("select#report-category"))


def test_going_back_to_the_original_focuses_the_status_line(host):
    card = changed_to_quarter(host)
    card.locator("button#original").click()
    wait_receipt(card, RECEIPT)
    assert focused(card.locator("#showing"))


def test_only_a_one_line_status_is_announced_after_a_change(host):
    card = asked(host)
    assert card.locator("main").get_attribute("aria-live") is None
    announce = card.locator("#announce")
    assert announce.get_attribute("role") == "status"
    host.evaluate("r => window.replies.push(r)", answered(SECOND))
    card.locator("select#grain").select_option("quarter")
    wait_receipt(card, SECOND)
    said = announce.text_content() or ""
    assert said.startswith("Now showing") and "quarter" in said and SECOND["id"] in said
    card.locator("button#original").click()
    wait_receipt(card, RECEIPT)
    said = announce.text_content() or ""
    assert said.startswith("Back to the original answer") and RECEIPT["id"] in said


def test_the_status_line_always_says_which_answer_is_on_show(host):
    card = asked(host)
    assert card.locator("#showing").inner_text() == "Original answer"
    host.evaluate("r => window.replies.push(r)", answered(SECOND))
    card.locator("select#grain").select_option("quarter")
    wait_receipt(card, SECOND)
    assert card.locator("#showing").inner_text() == (
        "Changed: net_revenue by sales_order.country, quarter grain"
    )


def test_the_back_button_says_where_it_goes(host):
    card = changed_to_quarter(host)
    assert card.locator("button#original").inner_text() == "Back to original answer"


def test_a_change_the_server_never_answers_times_out_and_frees_the_controls(clocked_host):
    card = asked(clocked_host)
    card.locator("select#grain").select_option("quarter")
    updating = card.locator("#updating")
    updating.wait_for(timeout=5000)
    assert updating.inner_text() == "Updating…"
    assert card.locator("select#grain").is_disabled()
    clocked_host.clock.run_for(TIMEOUT_MS + 1000)
    error = card.locator("#update-error")
    error.wait_for(timeout=5000)
    assert error.inner_text() == (
        "The server did not answer in 30 s; the answer on show is unchanged."
    )
    assert card.locator("#updating").count() == 0
    assert card.locator("select#grain").is_enabled()
    assert RECEIPT["id"] in card.locator("#receipt").text_content()
    clocked_host.evaluate("r => window.replies.push(r)", answered(THIRD))
    card.locator("select#grain").select_option("year")
    wait_receipt(card, THIRD)


def test_a_report_the_server_never_answers_times_out_and_can_be_sent_again(clocked_host):
    card = asked(clocked_host)
    report(card)
    card.locator("#report-status", has_text="Sending").wait_for(timeout=5000)
    clocked_host.clock.run_for(TIMEOUT_MS + 1000)
    card.locator("#report-status", has_text="did not answer in 30 s").wait_for(timeout=5000)
    assert card.locator("button#report-send").is_enabled()


def test_a_model_context_the_host_refuses_is_named_on_the_card(refusing_host):
    host = refusing_host
    card = asked(host)
    host.evaluate("r => window.replies.push(r)", answered(SECOND))
    card.locator("select#grain").select_option("quarter")
    wait_receipt(card, SECOND)
    notice = card.locator("#model-notice")
    notice.wait_for(timeout=5000)
    assert notice.inner_text() == (
        f"The chat was not told about this change; mention receipt {SECOND['id']}"
        " if you ask about it."
    )


def test_a_refused_change_leads_with_plain_words_and_a_next_step(host):
    card = asked(host)
    host.evaluate("r => window.replies.push(r)", {"result": result(REFUSED_CHANGE)})
    card.locator("select#grain").select_option("quarter")
    error = card.locator("#update-error")
    error.wait_for(timeout=5000)
    assert error.inner_text() == (
        "The server could not make this change (unknown_field: sales_order.order_month)."
        " The answer on show is unchanged; try another change or ask in the chat."
    )


def test_a_refused_second_change_offers_the_original_answer(host):
    card = changed_to_quarter(host)
    host.evaluate("r => window.replies.push(r)", {"result": result(REFUSED_CHANGE)})
    card.locator("select#grain").select_option("year")
    card.locator("#update-error").wait_for(timeout=5000)
    assert "go back to the original answer or ask in the chat" in (
        card.locator("#update-error").inner_text()
    )


def test_the_report_form_labels_its_fields_and_says_what_it_sends(host):
    card = asked(host)
    card.locator("button#report-open").click()
    assert card.get_by_label("What is wrong?").evaluate("n => n.id") == "report-category"
    assert card.get_by_label("What did you expect?").evaluate("n => n.id") == "report-expected"
    assert card.locator("#report-includes").inner_text() == (
        "The report includes the question, the answer shown and the calls behind it."
    )


def test_after_a_report_is_sent_another_can_be_made(host):
    card = asked(host)
    host.evaluate("r => window.replies.push(r)", accepted(REPORT_ID))
    report(card)
    status = card.locator("#report-status", has_text=REPORT_ID)
    status.wait_for(timeout=5000)
    assert status.inner_text().startswith(f"Report sent · id {REPORT_ID}")
    host.evaluate("r => window.replies.push(r)", accepted(SECOND_REPORT_ID))
    report(card, "wrong value", "Smaller")
    card.locator("#report-status", has_text=SECOND_REPORT_ID).wait_for(timeout=5000)
    assert host.evaluate("window.calls")[-1]["arguments"]["category"] == "wrong value"


def test_controls_are_big_enough_to_touch_on_a_narrow_host(narrow_host):
    card = changed_to_quarter(narrow_host)
    assert card.locator("body").evaluate("b => b.ownerDocument.documentElement.clientWidth") <= (
        NARROW
    )
    drop = card.locator("button[data-drop]").first.bounding_box()
    assert drop and drop["width"] >= 24 and drop["height"] >= 24, drop
    card.locator("button#report-open").click()
    for selector in (
        "select#grain",
        "button#original",
        "select#report-category",
        "button#report-send",
    ):
        box = card.locator(selector).bounding_box()
        assert box and box["height"] >= 28, (selector, box)


def test_the_request_on_show_is_unchanged_by_a_timed_out_change(clocked_host):
    card = asked(clocked_host)
    card.locator("select#grain").select_option("quarter")
    card.locator("#updating").wait_for(timeout=5000)
    clocked_host.clock.run_for(TIMEOUT_MS + 1000)
    card.locator("#update-error").wait_for(timeout=5000)
    assert card.locator("select#grain").input_value() == REQUEST["time"]["grain"]
    assert clocked_host.evaluate("window.contexts") == []
