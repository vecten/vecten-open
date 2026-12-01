import importlib.util
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).parents[3] / "scripts" / "comment_lint.py"


@pytest.fixture(scope="module")
def comment_lint():
    spec = importlib.util.spec_from_file_location("comment_lint", SCRIPT)
    if spec is None or spec.loader is None:
        raise ImportError(f"cannot load {SCRIPT}")
    module = importlib.util.module_from_spec(spec)
    # dataclasses resolve their module through sys.modules while the class is created.
    sys.modules["comment_lint"] = module
    spec.loader.exec_module(module)
    yield module
    del sys.modules["comment_lint"]


def git(root: Path, *args: str) -> str:
    identity = ["-c", "user.name=Test", "-c", "user.email=test@example.invalid"]
    return subprocess.run(
        ["git", *identity, *args], cwd=root, check=True, capture_output=True, text=True
    ).stdout.strip()


@pytest.fixture
def repo(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    git(root, "init", "-q")
    (root / "a.py").write_text("x = 1\n")
    git(root, "add", "a.py")
    git(root, "commit", "-qm", "base")
    return root


@pytest.fixture
def windbag():
    found = shutil.which("windbag")
    assert found, "windbag comes with the dev group: uv sync --locked --all-packages"
    return Path(found)


def commit(root: Path, name: str, text: str) -> None:
    (root / name).write_text(text)
    git(root, "add", name)
    git(root, "commit", "-qm", f"add {name}")


def test_the_one_open_release_branch_is_the_base(comment_lint):
    assert comment_lint.pick_release_branch(["origin/release/0.2.0"]) == "origin/release/0.2.0"


@pytest.mark.parametrize(
    ("refs", "named", "hint"),
    [
        ([], "found none", "git fetch origin"),
        (["origin/release/0.1.1", "origin/release/0.2.0"], "0.1.1, ", "git fetch --prune"),
    ],
)
def test_anything_but_one_release_branch_is_refused(comment_lint, refs, named, hint):
    with pytest.raises(comment_lint.CommentLintError) as raised:
        comment_lint.pick_release_branch(refs)
    assert named in str(raised.value)
    assert hint in str(raised.value) and "BASE=" in str(raised.value)


def test_a_comment_the_branch_adds_is_linted_and_can_fail(comment_lint, repo, windbag):
    base = git(repo, "rev-parse", "HEAD")
    commit(repo, "b.py", "y = 2\n# Fixed in PROJ-1234 after the outage.\nz = 3\n")
    run = comment_lint.lint_branch(repo, base, windbag)
    assert (run.changed_files, run.exit_code) == (1, 1)
    assert "TICKET_ID" in run.output


def test_a_clean_branch_passes_with_its_files_counted(comment_lint, repo, windbag):
    base = git(repo, "rev-parse", "HEAD")
    commit(repo, "b.py", "y = 2\n")
    commit(repo, "c.py", "z = 3\n")
    run = comment_lint.lint_branch(repo, base, windbag)
    assert (run.changed_files, run.exit_code) == (2, 0)


def test_comments_already_in_the_base_are_not_linted(comment_lint, repo, windbag):
    commit(repo, "old.py", "y = 2\n# Fixed in PROJ-1234 after the outage.\nz = 3\n")
    base = git(repo, "rev-parse", "HEAD")
    commit(repo, "b.py", "w = 4\n")
    run = comment_lint.lint_branch(repo, base, windbag)
    assert (run.changed_files, run.exit_code) == (1, 0)


def test_the_scratch_worktree_is_removed(comment_lint, repo, windbag):
    base = git(repo, "rev-parse", "HEAD")
    commit(repo, "b.py", "y = 2\n")
    comment_lint.lint_branch(repo, base, windbag)
    assert len(git(repo, "worktree", "list").splitlines()) == 1


def test_a_relative_windbag_path_is_read_from_where_the_lint_starts(
    comment_lint, repo, windbag, monkeypatch
):
    base = git(repo, "rev-parse", "HEAD")
    commit(repo, "b.py", "y = 2\n")
    monkeypatch.chdir(windbag.parent.parent)
    run = comment_lint.lint_branch(repo, base, Path(windbag.parent.name) / windbag.name)
    assert (run.changed_files, run.exit_code) == (1, 0)


def test_a_missing_windbag_is_named(comment_lint, repo, tmp_path):
    base = git(repo, "rev-parse", "HEAD")
    with pytest.raises(comment_lint.CommentLintError, match="no windbag at .*uv sync"):
        comment_lint.lint_branch(repo, base, tmp_path / "windbag")
