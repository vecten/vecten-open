#!/usr/bin/env python3
"""Lint the comments a branch adds since its base, as CI's comment-lint step does."""

from __future__ import annotations

import argparse
import subprocess
import sys
import tempfile
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

RELEASE_REFS = "refs/remotes/origin/release/*"
GIT_TIMEOUT_SECONDS = 60
WINDBAG_TIMEOUT_SECONDS = 300
CONFIG_ERROR_EXIT = 2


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
            "expected one open release branch under origin/release/, found none. "
            "Run git fetch origin, or pass BASE=<commit>."
        )
    raise CommentLintError(
        f"expected one open release branch under origin/release/, found {', '.join(refs)}. "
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


def _git(cwd: Path, *args: str) -> str:
    result = subprocess.run(
        ["git", *args], cwd=cwd, capture_output=True, text=True, timeout=GIT_TIMEOUT_SECONDS
    )
    if result.returncode:
        raise CommentLintError(f"git {' '.join(args)} failed in {cwd}: {result.stderr.strip()}")
    return result.stdout.strip()


def _resolve_base(repo: Path, base: str | None) -> tuple[str, str]:
    if base:
        return _git(repo, "rev-parse", "--verify", f"{base}^{{commit}}"), base
    refs = _git(repo, "for-each-ref", "--format=%(refname:short)", RELEASE_REFS).splitlines()
    branch = pick_release_branch(refs)
    return _git(repo, "merge-base", "HEAD", branch), f"merge base with {branch}"


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", help="commit to compare with (default: the open release branch)")
    parser.add_argument("--windbag", type=Path, default=Path(".venv/bin/windbag"))
    args = parser.parse_args(argv)
    repo = Path.cwd()
    try:
        base, described = _resolve_base(repo, args.base)
        run = lint_branch(repo, base, args.windbag)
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
