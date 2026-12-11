#!/usr/bin/env python3
"""Fail when the branch lacks commits its base has, since CI checks the merge with the base."""

from __future__ import annotations

import argparse
import subprocess
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

# upstream first: in a fork's clone, origin is the fork, whose release branches are missing or
# stale, and the main repository is conventionally the upstream remote.
REMOTE_PREFERENCE = ("upstream", "origin")
RELEASE_HEADS = "refs/heads/release/*"
GIT_TIMEOUT_SECONDS = 60
BEHIND_EXIT = 1
CONFIG_ERROR_EXIT = 2


class BaseCheckError(Exception):
    """The base to compare with could not be settled, or git failed."""


@dataclass(frozen=True, slots=True)
class Verdict:
    base: str
    behind: int


def check_base(repo: Path, base: str | None) -> Verdict:
    """How many commits `base` (default: the remote's open release branch) has that HEAD lacks."""
    if base is None:
        base = _fetch_release_branch(repo)
    else:
        _git(repo, "rev-parse", "--verify", f"{base}^{{commit}}")
    return Verdict(base=base, behind=int(_git(repo, "rev-list", "--count", f"HEAD..{base}")))


def describe(verdict: Verdict) -> str:
    if verdict.behind == 0:
        return f"base check: up to date with {verdict.base}"
    commits = "commit" if verdict.behind == 1 else "commits"
    return (
        f"base check: {verdict.behind} {commits} behind {verdict.base}. CI checks the merge "
        f"with it, so a check that passes here can fail there. Run git rebase {verdict.base} "
        "(or merge it), then rerun."
    )


def _fetch_release_branch(repo: Path) -> str:
    # Asks the remote, not the local refs: a remote-tracking ref is only as new as the last
    # fetch, and a stale one is what lets a branch pass here and fail in CI.
    remotes = _git(repo, "remote").split()
    remote = next((name for name in REMOTE_PREFERENCE if name in remotes), None)
    if remote is None:
        raise BaseCheckError(
            f"no remote named {' or '.join(REMOTE_PREFERENCE)}; pass BASE=<commit> instead."
        )
    heads = _git_remote(repo, remote, "ls-remote", "--heads", remote, RELEASE_HEADS)
    branches = [line.split("refs/heads/", 1)[1] for line in heads.splitlines()]
    if len(branches) != 1:
        found = ", ".join(branches) or "none"
        raise BaseCheckError(
            f"expected one open release branch on {remote}, found {found}; pass BASE=<commit>."
        )
    branch = branches[0]
    tracking = f"{remote}/{branch}"
    refspec = f"+refs/heads/{branch}:refs/remotes/{tracking}"
    _git_remote(repo, remote, "fetch", "-q", "--no-tags", remote, refspec)
    return tracking


def _git_remote(repo: Path, remote: str, *args: str) -> str:
    try:
        return _git(repo, *args)
    except BaseCheckError as error:
        raise BaseCheckError(
            f"could not reach remote {remote}: {error}. Pass BASE=<commit> to check against "
            "a local commit instead."
        ) from error


def _git(repo: Path, *args: str) -> str:
    try:
        result = subprocess.run(
            ["git", *args], cwd=repo, capture_output=True, text=True, timeout=GIT_TIMEOUT_SECONDS
        )
    except subprocess.TimeoutExpired as error:
        raise BaseCheckError(
            f"git {' '.join(args)} timed out after {GIT_TIMEOUT_SECONDS}s"
        ) from error
    if result.returncode:
        raise BaseCheckError(f"git {' '.join(args)} failed: {result.stderr.strip()}")
    return result.stdout.strip()


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", help="commit to compare with (default: the open release branch)")
    args = parser.parse_args(argv)
    try:
        verdict = check_base(Path.cwd(), args.base)
    except BaseCheckError as error:
        print(f"base check: {error}", file=sys.stderr)
        return CONFIG_ERROR_EXIT
    if verdict.behind:
        print(describe(verdict), file=sys.stderr)
        return BEHIND_EXIT
    print(describe(verdict))
    return 0


if __name__ == "__main__":
    sys.exit(main())
