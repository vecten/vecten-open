"""Every branch on the warehouse kind ends in `assert_never`, so a kind no case handles fails
there instead of taking another kind's path."""

from types import SimpleNamespace
from typing import cast

import pytest

from vecten_platform.dbt import build_local, raw_replay
from vecten_platform.dbt.local_warehouse import LocalTarget, local_target
from vecten_platform.dbt.profile import profile_env
from vecten_platform.sync.context import RuntimeContext
from vecten_platform.sync.destination import build_destination, loader_connection
from vecten_shared.config import VectenConfig, WarehouseKind
from vecten_shared.output import Failure
from vecten_shared.provider import ConnectionSpec

UNHANDLED = cast(WarehouseKind, "duckdb")
SPEC = ConnectionSpec(kind=UNHANDLED, database="dw", role="loader", auth="password")


def unhandled():
    return pytest.raises(AssertionError, match="Expected code to be unreachable")


def target(tmp_path, spec=SPEC):
    return LocalTarget(
        kind=spec.kind, spec=spec, password="pw", env={}, in_process=True, workdir=tmp_path
    )


def test_profile_env():
    with unhandled():
        profile_env(SPEC, "pw")


def test_local_warehouse_description():
    with unhandled():
        build_local._local_warehouse(UNHANDLED)


def test_query_executor(tmp_path):
    with unhandled():
        build_local._executor(target(tmp_path))


def test_local_target(tmp_path):
    config = SimpleNamespace(
        warehouse=SimpleNamespace(kind=UNHANDLED, database="dw"),
        project=SimpleNamespace(name="acme"),
    )
    with unhandled(), local_target(cast(VectenConfig, config), tmp_path / "work"):
        pass


def test_replay_destination(tmp_path):
    with unhandled():
        raw_replay._destination(target(tmp_path))


def test_loader_connection(tmp_path):
    provider = SimpleNamespace(connection=lambda env, db: SPEC, get_secret=lambda name: "pw")
    ctx = SimpleNamespace(env="prod", project_root=tmp_path, provider=provider)
    with unhandled():
        loader_connection(cast(RuntimeContext, ctx))


def test_every_platform_branch_says_bigquery_is_not_available(tmp_path):
    spec = ConnectionSpec(kind="bigquery", database="acme-data", role="", auth="google")
    ctx = SimpleNamespace(
        env="prod", project_root=tmp_path, provider=SimpleNamespace(connection=lambda env, db: spec)
    )
    config = SimpleNamespace(
        warehouse=SimpleNamespace(kind="bigquery", database="dw"),
        project=SimpleNamespace(name="acme"),
    )

    def build():
        with local_target(cast(VectenConfig, config), tmp_path / "work"):
            pass

    for run in (
        lambda: profile_env(spec, ""),
        lambda: build_local._local_warehouse("bigquery"),
        lambda: build_local._executor(target(tmp_path, spec)),
        lambda: raw_replay._destination(target(tmp_path, spec)),
        lambda: loader_connection(cast(RuntimeContext, ctx)),
        lambda: build_destination(spec, ""),
        build,
    ):
        with pytest.raises(Failure, match="not available on BigQuery"):
            run()
