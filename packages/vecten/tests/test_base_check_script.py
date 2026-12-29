import importlib.util
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).parents[3] / "scripts" / "base_check.py"


@pytest.fixture(scope="module")
def base_check():
    spec = importlib.util.spec_from_file_location("base_check", SCRIPT)
    if spec is None or spec.loader is None:
        raise ImportError(f"cannot load {SCRIPT}")
    module = importlib.util.module_from_spec(spec)
    # dataclasses resolve their module through sys.modules while the class is created.
    sys.modules["base_check"] = module
    spec.loader.exec_module(module)
    yield module
    del sys.modules["base_check"]


def git(root: Path, *args: str) -> str:
    identity = ["-c", "user.name=Test", "-c", "user.email=test@example.invalid"]
    return subprocess.run(
        ["git", *identity, *args], cwd=root, check=True, capture_output=True, text=True
    ).stdout.strip()


def commit(root: Path, name: str) -> str:
    (root / name).write_text(f"{name}\n")
    git(root, "add", name)
    git(root, "commit", "-qm", f"add {name}")
    return git(root, "rev-parse", "HEAD")


@pytest.fixture
def remote(tmp_path):
    """A bare repository holding release/0.3.0, standing in for GitHub."""
    seed = tmp_path / "seed"
    seed.mkdir()
    git(seed, "init", "-q", "-b", "release/0.3.0")
    commit(seed, "a.py")
    bare = tmp_path / "remote.git"
    git(tmp_path, "clone", "-q", "--bare", str(seed), str(bare))
    return bare


@pytest.fixture
def clone(tmp_path, remote):
    root = tmp_path / "clone"
    git(tmp_path, "clone", "-q", "-b", "release/0.3.0", str(remote), str(root))
    git(root, "switch", "-q", "-c", "feature")
    return root


def land_on_remote(tmp_path: Path, remote: Path, branch: str, name: str) -> None:
    """Another pull request merges into `branch` after the clone was taken."""
    other = tmp_path / f"other-{name}"
    git(tmp_path, "clone", "-q", str(remote), str(other))
    # A branch the remote lacks yet starts from the open release branch, as a release cut does.
    remote_branches = git(other, "branch", "-r")
    start = f"origin/{branch}" if f"origin/{branch}" in remote_branches else "origin/release/0.3.0"
    git(other, "switch", "-q", "-C", branch, start)
    commit(other, name)
    git(other, "push", "-q", "origin", branch)


def test_a_branch_holding_every_commit_of_the_release_branch_passes(base_check, clone):
    commit(clone, "feature.py")
    verdict = base_check.check_base(clone, base=None)
    assert verdict.behind == 0
    assert verdict.base == "origin/release/0.3.0"


def test_a_commit_merged_after_the_branch_was_cut_fails_it(base_check, tmp_path, remote, clone):
    commit(clone, "feature.py")
    land_on_remote(tmp_path, remote, "release/0.3.0", "merged.py")
    # The clone has not fetched: the check must see the remote, not the stale local ref.
    verdict = base_check.check_base(clone, base=None)
    assert verdict.behind == 1
    assert verdict.base == "origin/release/0.3.0"


def test_the_upstream_remote_is_the_base_in_a_fork(base_check, tmp_path, remote, clone):
    fork = tmp_path / "fork.git"
    git(tmp_path, "clone", "-q", "--bare", str(remote), str(fork))
    git(clone, "remote", "rename", "origin", "upstream")
    git(clone, "remote", "add", "origin", str(fork))
    land_on_remote(tmp_path, remote, "release/0.3.0", "merged.py")
    verdict = base_check.check_base(clone, base=None)
    assert (verdict.base, verdict.behind) == ("upstream/release/0.3.0", 1)


def test_two_open_release_branches_leave_the_base_unsettled(base_check, tmp_path, remote, clone):
    # A release cut has both open: the next branch exists before the current one merges.
    land_on_remote(tmp_path, remote, "release/0.4.0", "next.py")
    with pytest.raises(base_check.BaseUnsettled) as raised:
        base_check.check_base(clone, base=None)
    assert "release/0.3.0, release/0.4.0" in str(raised.value)


def test_no_open_release_branch_leaves_the_base_unsettled(base_check, remote, clone):
    git(remote, "branch", "-m", "release/0.3.0", "main")
    with pytest.raises(base_check.BaseUnsettled, match="found none"):
        base_check.check_base(clone, base=None)


def test_an_unreachable_remote_leaves_the_base_unsettled_naming_it(base_check, tmp_path, clone):
    git(clone, "remote", "set-url", "origin", str(tmp_path / "missing.git"))
    with pytest.raises(base_check.BaseUnsettled, match="could not reach remote origin"):
        base_check.check_base(clone, base=None)


def test_a_clone_without_a_known_remote_leaves_the_base_unsettled(base_check, clone):
    git(clone, "remote", "rename", "origin", "elsewhere")
    with pytest.raises(base_check.BaseUnsettled, match="no remote named upstream or origin"):
        base_check.check_base(clone, base=None)


def test_a_hotfix_branch_is_compared_with_main(base_check, tmp_path, remote, clone):
    git(remote, "branch", "main", "release/0.3.0")
    git(clone, "switch", "-q", "-c", "hotfix/leak")
    land_on_remote(tmp_path, remote, "release/0.3.0", "merged.py")
    verdict = base_check.check_base(clone, base=None)
    assert (verdict.base, verdict.behind) == ("origin/main", 0)
    land_on_remote(tmp_path, remote, "main", "released.py")
    assert base_check.check_base(clone, base=None).behind == 1


def test_a_given_base_is_compared_without_the_network(base_check, tmp_path, clone):
    base = git(clone, "rev-parse", "HEAD")
    git(clone, "switch", "-q", "-c", "elsewhere")
    commit(clone, "ahead.py")
    git(clone, "switch", "-q", "feature")
    git(clone, "remote", "set-url", "origin", str(tmp_path / "missing.git"))
    verdict = base_check.check_base(clone, base="elsewhere")
    assert (verdict.base, verdict.behind) == ("elsewhere", 1)
    assert base_check.check_base(clone, base=base).behind == 0


def test_the_command_exits_one_and_names_the_fix_when_behind(tmp_path, remote, clone):
    land_on_remote(tmp_path, remote, "release/0.3.0", "merged.py")
    result = subprocess.run(
        [sys.executable, str(SCRIPT)], cwd=clone, capture_output=True, text=True, check=False
    )
    assert result.returncode == 1
    assert "1 commit behind origin/release/0.3.0" in result.stderr
    assert "git rebase origin/release/0.3.0" in result.stderr
    assert "BASE=$(git merge-base HEAD origin/release/0.3.0)" in result.stderr


def test_the_command_warns_and_exits_zero_when_the_base_is_unsettled(base_check, tmp_path, clone):
    git(clone, "remote", "set-url", "origin", str(tmp_path / "missing.git"))
    result = subprocess.run(
        [sys.executable, str(SCRIPT)], cwd=clone, capture_output=True, text=True, check=False
    )
    assert result.returncode == 0
    assert result.stderr.startswith(f"{base_check.WARNING_PREFIX}base check skipped: ")
    # preflight finds the warning by its line, so git's multi-line errors must fold into it.
    assert len(result.stderr.splitlines()) == 1


def test_the_command_exits_two_when_the_given_base_does_not_exist(clone):
    result = subprocess.run(
        [sys.executable, str(SCRIPT), "--base", "no-such-commit"],
        cwd=clone,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 2
    assert result.stderr.startswith("base check: ") and "no-such-commit" in result.stderr
