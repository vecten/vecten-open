import pytest
from mcp.types import CallToolResult, ClientCapabilities, ImageContent, TextContent

from vecten_mcp.answer_panels import (
    TOOL_PANELS,
    check_declared_panels,
    declares_ui,
    shipped_panel,
    with_structured_body,
)


def text(body, *, is_error=False):
    return CallToolResult(content=[TextContent(type="text", text=body)], is_error=is_error)


@pytest.mark.parametrize(
    "result",
    [
        text("plain words"),
        text('["a", "list"]'),
        CallToolResult(content=[ImageContent(type="image", data="AA==", mime_type="image/png")]),
        CallToolResult(content=[]),
    ],
)
def test_a_body_that_is_not_a_json_object_is_left_alone(result):
    assert with_structured_body(result) == result


def test_a_json_object_body_is_mirrored_without_touching_the_text():
    result = text('{\n  "rows": [\n    [1]\n  ]\n}')
    mirrored = with_structured_body(result)
    assert mirrored.structured_content == {"rows": [[1]]}
    assert mirrored.content == result.content


def test_plain_error_text_becomes_an_error_body():
    assert with_structured_body(
        text("Tool execution failed", is_error=True)
    ).structured_content == {"error": "Tool execution failed"}


@pytest.mark.parametrize(
    ("capabilities", "expected"),
    [
        (None, False),
        (ClientCapabilities(), False),
        (ClientCapabilities(extensions={"io.example/other": {}}), False),
        (ClientCapabilities(extensions={"io.modelcontextprotocol/ui": {}}), True),
    ],
)
def test_only_a_declared_ui_extension_counts(capabilities, expected):
    assert declares_ui(capabilities) is expected


def test_startup_refuses_a_tool_whose_panel_is_not_shipped():
    with pytest.raises(RuntimeError, match=r"query_metrics.*ui://vecten/missing"):
        check_declared_panels({"query_metrics": "ui://vecten/missing"})


def test_every_declared_panel_is_shipped():
    check_declared_panels(TOOL_PANELS)


def test_the_answer_card_loads_nothing_from_any_origin():
    import re

    html = shipped_panel("ui://vecten/answer-card")
    assert html.lstrip().lower().startswith("<!doctype html>")
    # SVG's namespace name is an identifier the browser never fetches.
    html = html.replace('"http://www.w3.org/2000/svg"', '""')
    assert not re.search(r"\b(src|href|action|srcset|poster)\s*=", html, re.I)
    assert not re.search(r"https?:|//[a-z0-9]|@import|url\(", html, re.I)


def test_the_answer_card_has_no_way_to_turn_a_value_into_markup_code_or_a_link():
    import re

    html = shipped_panel("ui://vecten/answer-card")
    script = html[html.index("<script>") : html.index("</script>")]
    sinks = (
        r"innerHTML|outerHTML|insertAdjacentHTML|document\.write|\beval\(|new Function|srcdoc|"
        r"\.href\b|\.src\b|<a[\s>]|javascript:|\blocation\b|window\.open"
    )
    assert not re.search(sinks, script), re.findall(sinks, script)
    assert not re.search(r"""["']on[a-z]+["']\s*:""", script), "inline event attribute"
