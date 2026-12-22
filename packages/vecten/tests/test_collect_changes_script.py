import importlib.util
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).parents[3]
SCRIPT = REPO / "scripts" / "collect_changes.py"

CHANGELOG = """# Changelog

Intro.

## [Unreleased]

## [0.2.1] - 2026-12-09

### Fixed

- An old fix.

[Unreleased]: https://github.com/vecten/vecten-open/compare/v0.2.1...HEAD
[0.2.1]: https://github.com/vecten/vecten-open/compare/v0.2.0...v0.2.1
"""


@pytest.fixture(scope="module")
def collect():
    spec = importlib.util.spec_from_file_location("collect_changes", SCRIPT)
    if spec is None or spec.loader is None:
        raise ImportError(f"cannot load {SCRIPT}")
    module = importlib.util.module_from_spec(spec)
    # dataclasses resolve their module through sys.modules while the class is created.
    sys.modules["collect_changes"] = module
    spec.loader.exec_module(module)
    yield module
    del sys.modules["collect_changes"]


def fragment(collect, name, text):
    return collect.parse_fragment(name, text)


def test_fragments_become_the_version_section_in_keep_a_changelog_order(collect):
    fragments = [
        fragment(collect, "zz-port.fixed.md", "- The port is read from the config.\n"),
        fragment(collect, "aa-flag.added.md", "- A `--json` flag on\n  `vecten status`.\n"),
        fragment(collect, "bb-cve.security.md", "- Bump urllib3 for a CVE.\n"),
        fragment(collect, "ab-retry.fixed.md", "- Retries back off.\n"),
    ]
    released = collect.release_changelog(CHANGELOG, fragments, "0.3.0", "2026-12-20")
    assert released.split("## [0.2.1]")[0] == (
        "# Changelog\n\nIntro.\n\n## [Unreleased]\n\n## [0.3.0] - 2026-12-20\n\n"
        "### Added\n\n- A `--json` flag on\n  `vecten status`.\n\n"
        "### Fixed\n\n- Retries back off.\n- The port is read from the config.\n\n"
        "### Security\n\n- Bump urllib3 for a CVE.\n\n"
    )


def test_entries_still_written_under_unreleased_are_kept_before_the_fragments(collect):
    changelog = CHANGELOG.replace(
        "## [Unreleased]\n", "## [Unreleased]\n\n### Fixed\n\n- A hand-written fix.\n"
    )
    fragments = [fragment(collect, "port.fixed.md", "- The port fix.\n")]
    released = collect.release_changelog(changelog, fragments, "0.3.0", "2026-12-20")
    assert "## [Unreleased]\n\n## [0.3.0] - 2026-12-20\n\n### Fixed\n\n" in released
    assert "- A hand-written fix.\n- The port fix.\n\n## [0.2.1]" in released


def test_the_compare_links_move_to_the_new_version(collect):
    fragments = [fragment(collect, "port.fixed.md", "- The port fix.\n")]
    released = collect.release_changelog(CHANGELOG, fragments, "0.3.0", "2026-12-20")
    assert released.endswith(
        "[Unreleased]: https://github.com/vecten/vecten-open/compare/v0.3.0...HEAD\n"
        "[0.3.0]: https://github.com/vecten/vecten-open/compare/v0.2.1...v0.3.0\n"
        "[0.2.1]: https://github.com/vecten/vecten-open/compare/v0.2.0...v0.2.1\n"
    )


@pytest.mark.parametrize(
    ("name", "text", "named"),
    [
        ("port.bugfix.md", "- The port fix.\n", "added, changed, deprecated"),
        ("port.md", "- The port fix.\n", "<name>.<section>.md"),
        ("port.fixed.md", "The port fix.\n", "start with '- '"),
        ("port.fixed.md", "\n", "is empty"),
    ],
)
def test_a_malformed_fragment_is_refused_naming_the_file(collect, name, text, named):
    with pytest.raises(collect.ChangelogError) as raised:
        collect.parse_fragment(name, text)
    assert name in str(raised.value) and named in str(raised.value)


def test_a_release_with_nothing_to_say_is_refused(collect):
    with pytest.raises(collect.ChangelogError, match="nothing to release"):
        collect.release_changelog(CHANGELOG, [], "0.3.0", "2026-12-20")


@pytest.mark.parametrize(("version", "named"), [("0.2.1", "already"), ("0.3", "X.Y.Z")])
def test_a_version_already_released_or_malformed_is_refused(collect, version, named):
    fragments = [fragment(collect, "port.fixed.md", "- The port fix.\n")]
    with pytest.raises(collect.ChangelogError, match=named):
        collect.release_changelog(CHANGELOG, fragments, version, "2026-12-20")


def test_every_fragment_in_the_repository_is_well_formed(collect):
    # CI runs this, so a misnamed fragment fails its pull request, not the release.
    collect.load_fragments(REPO / "changes")


def run_script(changelog: Path, changes: Path, *extra: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(SCRIPT), "0.3.0", "2026-12-20", "--changelog", str(changelog),
         "--changes", str(changes), *extra],
        capture_output=True, text=True, check=False,
    )  # fmt: skip


@pytest.fixture
def tree(tmp_path):
    changelog = tmp_path / "CHANGELOG.md"
    changelog.write_text(CHANGELOG)
    changes = tmp_path / "changes"
    changes.mkdir()
    (changes / "README.md").write_text("How to write a fragment.\n")
    (changes / "port.fixed.md").write_text("- The port fix.\n")
    return changelog, changes


def test_a_dry_run_prints_the_section_and_changes_nothing(tree):
    changelog, changes = tree
    result = run_script(changelog, changes, "--dry-run")
    assert result.returncode == 0, result.stderr
    assert "## [0.3.0] - 2026-12-20" in result.stdout and "- The port fix." in result.stdout
    assert changelog.read_text() == CHANGELOG
    assert sorted(p.name for p in changes.iterdir()) == ["README.md", "port.fixed.md"]


def test_a_run_writes_the_changelog_and_removes_only_the_fragments(tree):
    changelog, changes = tree
    result = run_script(changelog, changes)
    assert result.returncode == 0, result.stderr
    assert "## [0.3.0] - 2026-12-20\n\n### Fixed\n\n- The port fix.\n" in changelog.read_text()
    assert [p.name for p in changes.iterdir()] == ["README.md"]


def test_a_refused_run_exits_two_and_changes_nothing(tree):
    changelog, changes = tree
    (changes / "bad.bugfix.md").write_text("- Wrong section.\n")
    result = run_script(changelog, changes)
    assert result.returncode == 2
    assert result.stderr.startswith("collect changes: ") and "bad.bugfix.md" in result.stderr
    assert changelog.read_text() == CHANGELOG
    assert (changes / "port.fixed.md").exists()
