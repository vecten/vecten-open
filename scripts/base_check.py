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
HOTFIX_PREFIX = "hotfix/"
HOTFIX_BASE = "main"
# preflight looks for this at the start of a line: make turns every failing exit code into 2,
# so an exit code of its own could not tell a warning from a failure.
WARNING_PREFIX = "preflight warning: "
GIT_TIMEOUT_SECONDS = 60
BEHIND_EXIT = 1
CONFIG_ERROR_EXIT = 2


class BaseCheckError(Exception):
    """The given base does not exist, or git failed locally."""


class BaseUnsettled(Exception):
    """The remote does not say which base to compare with, or cannot be reached."""


@dataclass(frozen=True, slots=True)
class Verdict:
    base: str
    behind: int


def check_base(repo: Path, base: str | None) -> Verdict:
    """How many commits `base` has that HEAD lacks.

    The default base is the remote's open release branch, or main for a hotfix branch.
    """
    if base is None:
        base = _fetch_default_base(repo)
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
        "(or merge it), then rerun. To run the other steps on the branch as it is, pass "
        f"BASE=$(git merge-base HEAD {verdict.base})."
    )


def _fetch_default_base(repo: Path) -> str:
    # Asks the remote, not the local refs: a remote-tracking ref is only as new as the last
    # fetch, and a stale one is what lets a branch pass here and fail in CI.
    remotes = _git(repo, "remote").split()
    remote = next((name for name in REMOTE_PREFERENCE if name in remotes), None)
    if remote is None:
        raise BaseUnsettled(f"no remote named {' or '.join(REMOTE_PREFERENCE)}")
    if _git(repo, "branch", "--show-current").startswith(HOTFIX_PREFIX):
        branch = HOTFIX_BASE
    else:
        branch = _open_release_branch(repo, remote)
    tracking = f"{remote}/{branch}"
    refspec = f"+refs/heads/{branch}:refs/remotes/{tracking}"
    _git_remote(repo, remote, "fetch", "-q", "--no-tags", remote, refspec)
    return tracking


def _open_release_branch(repo: Path, remote: str) -> str:
    heads = _git_remote(repo, remote, "ls-remote", "--heads", remote, RELEASE_HEADS)
    branches = [line.split("refs/heads/", 1)[1] for line in heads.splitlines()]
    if len(branches) != 1:
        found = ", ".join(branches) or "none"
        raise BaseUnsettled(f"expected one open release branch on {remote}, found {found}")
    return branches[0]


def _git_remote(repo: Path, remote: str, *args: str) -> str:
    try:
        return _git(repo, *args)
    except BaseCheckError as error:
        raise BaseUnsettled(f"could not reach remote {remote}: {error}") from error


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
    parser.add_argument(
        "--base",
        help="commit to compare with (default: the open release branch, or main for a hotfix)",
    )
    args = parser.parse_args(argv)
    try:
        verdict = check_base(Path.cwd(), args.base)
    except BaseCheckError as error:
        print(f"base check: {error}", file=sys.stderr)
        return CONFIG_ERROR_EXIT
    except BaseUnsettled as reason:
        # One line: git's own errors span several, and preflight reads only the marked one.
        text = " ".join(str(reason).split())
        print(
            f"{WARNING_PREFIX}base check skipped: {text}. The branch may lack commits CI merges "
            "it with; pass BASE=<commit> to compare with a local commit.",
            file=sys.stderr,
        )
        return 0
    if verdict.behind:
        print(describe(verdict), file=sys.stderr)
        return BEHIND_EXIT
    print(describe(verdict))
    return 0


if __name__ == "__main__":
    sys.exit(main())
