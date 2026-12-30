"""Shipping to Google Cloud hosts, which pull their release (`vecten.deploy.pull_ship`).

A host reads the bucket with its own account, so nothing is handed to it first, and its agent
generates Airflow's keys, because its containers run under another account.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from pathlib import Path

from vecten.deploy import pull_ship, shipping
from vecten.deploy.gcp import sql
from vecten_shared.provider.environment import EnvironmentOutputs

sleep = time.sleep
clock = time.monotonic
poll = shipping.poll


def postgres_authorities(outputs: EnvironmentOutputs) -> dict[str, bytes]:
    """One download for every instance: Google signs a region's databases with one bundle."""
    if not outputs.postgres:
        return {}
    bundle = sql.fetch_ca_bundle(outputs.region)
    return dict.fromkeys(outputs.postgres, bundle)


def status_key(host: str, commit: str) -> str:
    """Under a folder only the host's own account writes: containers run as another one, and
    could otherwise answer for the agent."""
    return f"ship-status/{host}/{commit}.json"


def _no_answer(window: int) -> str:
    return "the VM may still be booting, or its vecten-watch.timer may not be running"


def ship_host(
    store: pull_ship.Bucket,
    outputs: EnvironmentOutputs,
    known_values: Callable[[], set[str]],
    host: str,
    bundle: Path,
    commit: str,
) -> list[str]:
    """Ship `bundle` to `host` through its watcher; the orphaned service volumes it reported.

    Every ship gets the first-ship window, because nothing here tells a VM the last apply
    replaced from one that has been running. A new VM ships whatever its pointer names, so the
    pointer of the one it replaced needs no special care.
    """
    return pull_ship.PullShip(
        store=store,
        outputs=outputs,
        status_key=status_key,
        known_values=known_values,
        no_answer=_no_answer,
        prepare=lambda: None,
        sleep=sleep,
        clock=clock,
        poll=poll,
    ).ship_host(host, bundle, commit, first=True, new_server=False)
