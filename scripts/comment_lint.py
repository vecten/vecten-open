#!/usr/bin/env python3
"""Lint the comments a branch adds since its base, as CI's comment-lint step does."""

from __future__ import annotations

import argparse
import shutil
import signal
import subprocess
import sys
import tempfile
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from types import FrameType

# upstream first: in a fork's clone, origin is the fork, whose release branches are missing or
# stale, and the main repository is conventionally the upstream remote.
RELEASE_REF_PATTERNS = ("refs/remotes/upstream/release/*", "refs/remotes/origin/release/*")
GIT_TIMEOUT_SECONDS = 60
WINDBAG_TIMEOUT_SECONDS = 300
CONFIG_ERROR_EXIT = 2
SIGNAL_EXIT_BASE = 128
# preflight stops a step by signalling its process group; Python's default handling of these
# would skip the cleanup that removes the scratch worktree.
STOP_SIGNALS = (signal.SIGTERM, signal.SIGHUP)


class CommentLintError(Exception):
    """The base to compare with could not be settled, or git failed."""


@dataclass(frozen=True, slots=True)
class LintRun:
    exit_code: int
    changed_files: int
    output: str


def pick_release_branch(refs: Sequence[str]) -> str:
    """The one open release branch; stale or missing refs are refused, never guessed between."""
    if len(refs) == 1:
        return refs[0]
    if not refs:
        raise CommentLintError(
            "expected one open release branch under upstream/release/ or origin/release/, "
            "found none. Run git fetch origin; in a fork, fetch the main repository as the "
            "upstream remote, or pass BASE=<commit>."
        )
    raise CommentLintError(
        f"expected one open release branch, found {', '.join(refs)}. "
        "Run git fetch --prune to drop merged ones, or pass BASE=<commit>."
    )


def lint_branch(repo: Path, base: str, windbag: Path) -> LintRun:
    """Stage HEAD's tree over `base` in a scratch worktree and run windbag on what is staged."""
    # Absolute before it runs inside the scratch worktree, where a relative path means nothing.
    windbag = windbag.resolve()
    if not windbag.is_file():
        raise CommentLintError(f"no windbag at {windbag}; run uv sync --locked --all-packages")
    head = _git(repo, "rev-parse", "HEAD")
    with tempfile.TemporaryDirectory(prefix="comment-lint-") as parent:
        scratch = Path(parent) / "tree"
        _git(repo, "worktree", "add", "-q", "--detach", "--no-checkout", str(scratch), base)
        try:
            _git(scratch, "read-tree", "--reset", "-u", head)
            changed = _git(scratch, "diff", "--cached", "--name-only")
            result = subprocess.run(
                [str(windbag), "check", "--staged"],
                cwd=scratch,
                capture_output=True,
                text=True,
                timeout=WINDBAG_TIMEOUT_SECONDS,
            )
        finally:
            _git(repo, "worktree", "remove", "--force", str(scratch))
    return LintRun(
        exit_code=result.returncode,
        changed_files=len(changed.splitlines()),
        output=result.stdout + result.stderr,
    )


def resolve_base(repo: Path, base: str | None) -> tuple[str, str]:
    """The commit to compare with, and how it was chosen."""
    if base:
        return _git(repo, "rev-parse", "--verify", f"{base}^{{commit}}"), base
    refs: list[str] = []
    for pattern in RELEASE_REF_PATTERNS:
        refs = _git(repo, "for-each-ref", "--format=%(refname:short)", pattern).splitlines()
        if refs:
            break
    branch = pick_release_branch(refs)
    try:
        merge_base = _git(repo, "merge-base", "HEAD", branch)
    except CommentLintError as error:
        if _git(repo, "rev-parse", "--is-shallow-repository") == "true":
            raise CommentLintError(
                f"no merge base with {branch} in this shallow clone; "
                "run git fetch --unshallow, or pass BASE=<commit>."
            ) from error
        raise
    return merge_base, f"merge base with {branch}"


def _git(cwd: Path, *args: str) -> str:
    result = subprocess.run(
        ["git", *args], cwd=cwd, capture_output=True, text=True, timeout=GIT_TIMEOUT_SECONDS
    )
    if result.returncode:
        raise CommentLintError(f"git {' '.join(args)} failed in {cwd}: {result.stderr.strip()}")
    return result.stdout.strip()


def _windbag_on_path() -> Path:
    # On PATH, not under .venv: the script runs under uv run, whose environment may live
    # elsewhere (UV_PROJECT_ENVIRONMENT).
    found = shutil.which("windbag")
    if found is None:
        raise CommentLintError("no windbag on PATH; run uv sync --locked --all-packages")
    return Path(found)


def _exit_on_signal(signum: int, _frame: FrameType | None) -> None:
    raise SystemExit(SIGNAL_EXIT_BASE + signum)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", help="commit to compare with (default: the open release branch)")
    parser.add_argument("--windbag", type=Path, help="windbag to run (default: the one on PATH)")
    args = parser.parse_args(argv)
    for signum in STOP_SIGNALS:
        signal.signal(signum, _exit_on_signal)
    repo = Path.cwd()
    try:
        windbag: Path = args.windbag or _windbag_on_path()
        base, described = resolve_base(repo, args.base)
        run = lint_branch(repo, base, windbag)
    except CommentLintError as error:
        print(f"comment lint: {error}", file=sys.stderr)
        return CONFIG_ERROR_EXIT
    print(
        f"comment lint: {run.changed_files} file(s) changed in committed HEAD "
        f"since {base[:12]} ({described})"
    )
    print(run.output, end="")
    return run.exit_code


if __name__ == "__main__":
    sys.exit(main())
