import importlib.util
import shutil
import signal
import subprocess
import sys
import time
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


def test_a_forks_upstream_release_branch_is_preferred_to_its_own(comment_lint, repo):
    # In a fork's clone, origin is the fork: its release branches are missing or stale.
    head = git(repo, "rev-parse", "HEAD")
    git(repo, "update-ref", "refs/remotes/upstream/release/0.2.0", head)
    git(repo, "update-ref", "refs/remotes/origin/release/0.1.1", head)
    base, described = comment_lint.resolve_base(repo, None)
    assert (base, described) == (head, "merge base with upstream/release/0.2.0")


def test_no_release_branch_tells_a_fork_how_to_name_its_base(comment_lint):
    with pytest.raises(comment_lint.CommentLintError, match="upstream.*BASE="):
        comment_lint.pick_release_branch([])


def test_a_shallow_clone_without_the_merge_base_is_told_to_unshallow(comment_lint, repo, tmp_path):
    git(repo, "branch", "release/0.2.0")
    commit(repo, "b.py", "y = 2\n")
    shallow = tmp_path / "shallow"
    git(tmp_path, "clone", "-q", "--depth", "1", "--no-single-branch", repo.as_uri(), str(shallow))
    with pytest.raises(comment_lint.CommentLintError, match="git fetch --unshallow"):
        comment_lint.resolve_base(shallow, None)


def test_a_windbag_missing_from_path_is_named(comment_lint, repo, tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("PATH", str(tmp_path / "empty"))
    monkeypatch.chdir(repo)
    assert comment_lint.main(["--base", "HEAD"]) == comment_lint.CONFIG_ERROR_EXIT
    assert "no windbag on PATH" in capsys.readouterr().err


@pytest.mark.parametrize("signum", [signal.SIGTERM, signal.SIGHUP])
def test_a_stop_signal_mid_lint_still_removes_the_scratch_worktree(repo, tmp_path, signum):
    # preflight stops a step by signalling its process group; Python's default handling of
    # these signals would skip the cleanup that removes the worktree.
    base = git(repo, "rev-parse", "HEAD")
    commit(repo, "b.py", "y = 2\n")
    started = tmp_path / "started"
    fake_windbag = tmp_path / "windbag"
    fake_windbag.write_text(f'#!/bin/sh\ntouch "{started}"\nexec sleep 60\n')
    fake_windbag.chmod(0o755)
    process = subprocess.Popen(
        [sys.executable, str(SCRIPT), "--base", base, "--windbag", str(fake_windbag)],
        cwd=repo,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline and not started.exists():
            time.sleep(0.05)
        assert started.exists()
        process.send_signal(signum)
        assert process.wait(timeout=10) == 128 + signum
    finally:
        process.kill()
        process.wait()
    assert len(git(repo, "worktree", "list").splitlines()) == 1
