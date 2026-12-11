import pytest
from mcp.types import CallToolResult, ClientCapabilities, ImageContent, TextContent

from vecten_mcp.answer_panels import declares_ui, with_structured_body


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
