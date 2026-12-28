"""IAM policies as sets of grants, so that a rerun changes only what differs.

A policy is one document that every writer replaces whole. Google refuses a write whose `etag` is
out of date, so a change is computed again from a new read when someone else wrote in between.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Collection, Iterable
from typing import NamedTuple

from vecten.deploy.gcp.api import GoogleError
from vecten_shared.output import ExitCode, Failure

WRITE_TRIES = 15
RETRY_SECONDS = 4
_DELETED = re.compile(r"deleted:(serviceAccount:[^?]+)\?uid=.*")


class Grant(NamedTuple):
    role: str
    member: str
    title: str = ""
    expression: str = ""
    description: str = ""


def service_account(email: str) -> str:
    return f"serviceAccount:{email}"


def grants_of(policy: dict) -> set[Grant]:
    found = set()
    for binding in policy.get("bindings") or []:
        condition = binding.get("condition") or {}
        for member in binding.get("members") or []:
            found.add(
                Grant(
                    binding["role"],
                    member,
                    condition.get("title", ""),
                    condition.get("expression", ""),
                    condition.get("description", ""),
                )
            )
    return found


def with_grants(policy: dict, grants: Iterable[Grant]) -> dict:
    """`policy` holding exactly `grants`; its etag and audit settings stay."""
    members: dict[tuple[str, str, str, str], list[str]] = {}
    for grant in sorted(grants):
        key = (grant.role, grant.title, grant.expression, grant.description)
        members.setdefault(key, []).append(grant.member)
    bindings = []
    for (role, title, expression, description), who in members.items():
        binding: dict = {"role": role, "members": who}
        if expression:
            binding["condition"] = {"title": title, "expression": expression}
            if description:
                binding["condition"]["description"] = description
        bindings.append(binding)
    # Conditions exist from version 3 on; a write under an older one drops them.
    return {**policy, "version": 3, "bindings": bindings}


def _account_of(member: str) -> str:
    """The member, or the live account a `deleted:` entry was for."""
    found = _DELETED.fullmatch(member)
    return found[1] if found else member


def reconciled(
    current: set[Grant], wanted: Collection[Grant], owned: Collection[str]
) -> set[Grant]:
    """`current` with every member of `owned` holding exactly what `wanted` gives it.

    An entry of a deleted account goes too: Google can turn it into one for a new account of the
    same name. Members outside `owned` keep what they have and only gain from `wanted`.
    """
    others = {g for g in current if _account_of(g.member) not in owned}
    return others | set(wanted)


def update(
    read: Callable[[], dict],
    write: Callable[[dict], object],
    change: Callable[[set[Grant]], set[Grant]],
    sleep: Callable[[float], None],
) -> bool:
    """Apply `change` to the policy; whether anything was written.

    Google answers 400 while it does not know a member yet, which lasts some seconds after an
    account is created.
    """
    for attempt in range(WRITE_TRIES):
        policy = read()
        current = grants_of(policy)
        target = change(current)
        if target == current:
            return False
        try:
            write(with_grants(policy, target))
        except GoogleError as error:
            if error.status not in (400, 404, 409, 412) or attempt == WRITE_TRIES - 1:
                raise
            sleep(1 if error.status in (409, 412) else RETRY_SECONDS)
        else:
            return True
    raise Failure(ExitCode.INTERNAL, "unreachable: the last try either wrote or raised")
