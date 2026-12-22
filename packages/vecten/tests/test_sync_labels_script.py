import importlib.util
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).parents[3] / "scripts" / "sync_labels.py"
LABELS = Path(__file__).parents[3] / ".github" / "labels.yml"


@pytest.fixture(scope="module")
def sync_labels():
    spec = importlib.util.spec_from_file_location("sync_labels", SCRIPT)
    if spec is None or spec.loader is None:
        raise ImportError(f"cannot load {SCRIPT}")
    module = importlib.util.module_from_spec(spec)
    # dataclasses resolve their module through sys.modules while the class is created.
    sys.modules["sync_labels"] = module
    spec.loader.exec_module(module)
    yield module
    del sys.modules["sync_labels"]


def test_parses_name_colour_and_description(sync_labels):
    text = '- name: "area: ci"\n  color: "5319e7"\n  description: "CI pipelines"\n'
    assert sync_labels.parse_labels(text) == (
        sync_labels.Label("area: ci", "5319e7", "CI pipelines"),
    )


@pytest.mark.parametrize(
    "text",
    [
        '- name: "x"\n  color: "5319e7"\n',
        '- name: "x"\n  color: "red"\n  description: "d"\n',
        '- name: ""\n  color: "5319e7"\n  description: "d"\n',
        '- name: "x"\n  color: "5319e7"\n  description: "d"\n' * 2,
    ],
)
def test_rejects_an_incomplete_invalid_or_duplicate_label(sync_labels, text):
    with pytest.raises(ValueError):
        sync_labels.parse_labels(text)


def test_each_label_is_created_or_updated_never_deleted(sync_labels):
    [command] = sync_labels.label_commands((sync_labels.Label("area: ci", "5319e7", "CI"),))
    assert command == [
        "gh",
        "label",
        "create",
        "area: ci",
        "--color",
        "5319e7",
        "--description",
        "CI",
        "--force",
    ]


def test_the_repository_labels_file_parses_and_keeps_the_issue_form_labels(sync_labels):
    names = {label.name for label in sync_labels.parse_labels(LABELS.read_text(encoding="utf-8"))}
    assert {"bug", "enhancement"} <= names
