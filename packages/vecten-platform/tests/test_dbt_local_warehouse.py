import json
import logging
import subprocess
from unittest import mock

import pytest

from vecten_platform.dbt.local_warehouse import disposable_postgres, snowflake_emulation
from vecten_platform.dbt.raw_replay import missing_fixtures, replay_fixtures
from vecten_shared.config import VectenConfig
from vecten_shared.output import ExitCode, Failure

from .docker_util import docker_available


def _fakesnow_connect(schema: str):
    import snowflake.connector

    return snowflake.connector.connect(
        account="fakesnow", user="u", password="p", database="WAREHOUSE", schema=schema
    )


def _pg_connect(target):
    import psycopg

    return psycopg.connect(
        host=target.spec.host,
        port=target.spec.port,
        user=target.spec.role,
        password=target.password,
        dbname="warehouse",
    )


def test_importing_the_local_build_modules_loads_no_heavy_dependency():
    import sys

    code = (
        "import sys, vecten_platform.dbt.local_warehouse, vecten_platform.dbt.raw_replay\n"
        "print(sorted({'dlt', 'dbt', 'fakesnow', 'psycopg2'} & set(sys.modules)))"
    )
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True)
    assert out.stdout.strip() == "[]"


def test_snowflake_emulation_answers_queries(tmp_path):
    with snowflake_emulation(tmp_path) as target:
        conn = _fakesnow_connect("PUBLIC")
        assert conn.cursor().execute("select 1 + 1").fetchone()[0] == 2
        assert target.kind == "snowflake" and target.env["DBT_THREADS"] == "1" and target.in_process
        assert target.spec.database == "WAREHOUSE"
    assert (tmp_path / "fakesnow" / "WAREHOUSE.db").is_file()


def test_snowflake_emulation_keeps_sqlglot_warnings_quiet(tmp_path, caplog):
    caplog.set_level(logging.WARNING)
    before = logging.getLogger("sqlglot").level
    with snowflake_emulation(tmp_path):
        _fakesnow_connect("PUBLIC").cursor().execute("show user functions in WAREHOUSE.PUBLIC")
    assert not [r for r in caplog.records if r.name.startswith("sqlglot")]
    assert logging.getLogger("sqlglot").level == before


def test_snowflake_emulation_accepts_copy_grants(tmp_path):
    # dbt-snowflake's `copy_grants: true` adds COPY GRANTS to every rebuild, and
    # `dbt-build-local` runs the same project against the emulation.
    with snowflake_emulation(tmp_path):
        cur = _fakesnow_connect("PUBLIC").cursor()
        cur.execute("create schema WAREHOUSE.MARTS")
        cur.execute("create or replace table WAREHOUSE.MARTS.T as (select 1 as id)")
        cur.execute(
            "create or replace transient table WAREHOUSE.MARTS.T copy grants as (select 2 as id)"
        )
        cur.execute(
            "create or replace view WAREHOUSE.MARTS.V copy grants as "
            "(select id from WAREHOUSE.MARTS.T)"
        )
        assert cur.execute("select id from WAREHOUSE.MARTS.V").fetchall() == [(2,)]


def test_dbt_snowflake_is_fitted_to_the_emulation_only_inside_it(tmp_path):
    from dbt.adapters.snowflake import SnowflakeAdapter
    from dbt.contracts.graph.manifest import Manifest

    hook = SnowflakeAdapter.pre_model_hook
    find = Manifest.find_materialization_macro_by_name
    asked = []

    def record(manifest, project_name, materialization_name, adapter_type):
        asked.append(materialization_name)

    with mock.patch.object(Manifest, "find_materialization_macro_by_name", record):
        # The emulated hook and the recorder ignore their instance, so neither is initialised.
        adapter = object.__new__(SnowflakeAdapter)
        manifest = object.__new__(Manifest)
        with snowflake_emulation(tmp_path):
            assert (
                SnowflakeAdapter.pre_model_hook(adapter, {"snowflake_warehouse": "BIG_WH"}) is None
            )
            for name in ("dynamic_table", "table", "view"):
                Manifest.find_materialization_macro_by_name(manifest, "acme", name, "snowflake")
        assert asked == ["table", "table", "view"]
    assert SnowflakeAdapter.pre_model_hook is hook
    assert Manifest.find_materialization_macro_by_name is find


def test_postgres_target_needs_docker(monkeypatch):
    monkeypatch.setattr("shutil.which", lambda name: None)
    with pytest.raises(Failure) as exc:
        with disposable_postgres("acme"):
            pass
    assert exc.value.code == ExitCode.PREREQUISITE and "Docker" in exc.value.message


@pytest.mark.docker
@pytest.mark.skipif(not docker_available(), reason="docker not reachable")
def test_disposable_postgres_is_removed_afterwards():
    with disposable_postgres("acme") as target:
        with _pg_connect(target) as conn:
            assert conn.execute("select 1").fetchone() == (1,)
        assert target.kind == "postgres" and not target.in_process
        assert target.env["WAREHOUSE_PORT"] == str(target.spec.port)
        name = target.env["VECTEN_LOCAL_PG_CONTAINER"]
        volumes = container_volumes(name)
        assert volumes
    out = subprocess.run(
        ["docker", "ps", "-a", "--filter", f"name={name}", "-q"], capture_output=True, text=True
    ).stdout
    assert out.strip() == ""
    assert not [volume for volume in volumes if volume_exists(volume)]


def container_volumes(name):
    template = '{{range .Mounts}}{{if eq .Type "volume"}}{{.Name}} {{end}}{{end}}'
    return subprocess.run(
        ["docker", "inspect", "-f", template, name], capture_output=True, text=True, check=True
    ).stdout.split()


def volume_exists(name):
    return (
        subprocess.run(["docker", "volume", "inspect", name], capture_output=True).returncode == 0
    )


def _project(tmp_path):
    fixtures = tmp_path / "connectors" / "demo" / "fixtures"
    fixtures.mkdir(parents=True)
    rows = [
        {"id": 1, "name": "Acme", "created_at": "2026-01-01T10:00:00+00:00"},
        {"id": 2, "name": "Beta", "created_at": "2026-01-02T10:00:00+00:00"},
    ]
    (fixtures / "company.jsonl").write_text("\n".join(json.dumps(r) for r in rows) + "\n")
    config = VectenConfig.model_validate(
        {
            "users": 2,
            "project": {"name": "acme", "scaffold_version": "0.1.0"},
            "connectors": [
                {"name": "demo", "source": "custom"},
                {"name": "empty", "source": "custom"},
            ],
        }
    )
    return tmp_path / "connectors", config


def test_an_input_sample_that_kept_no_rows_counts_as_fixtures(tmp_path):
    connectors_dir, config = _project(tmp_path)
    inputs = connectors_dir / "empty" / "fixtures" / "inputs"
    inputs.mkdir(parents=True)
    (inputs / "company.json").write_text('{"inputs": [], "expected": []}\n')
    assert missing_fixtures(connectors_dir, config) == []


def test_replay_into_the_emulation_lands_raw_tables(tmp_path):
    connectors_dir, config = _project(tmp_path)
    assert missing_fixtures(connectors_dir, config) == ["empty"]
    with snowflake_emulation(tmp_path) as target:
        loaded = replay_fixtures(target, connectors_dir, config)
        assert loaded == {"demo": ["company"], "empty": []}
        cur = _fakesnow_connect("RAW_DEMO").cursor()
        assert cur.execute("select count(*) from RAW_DEMO.COMPANY").fetchone()[0] == 2


def test_a_second_emulation_in_the_same_workdir_starts_empty(tmp_path):
    connectors_dir, config = _project(tmp_path)
    for _ in range(2):
        with snowflake_emulation(tmp_path / "work") as target:
            replay_fixtures(target, connectors_dir, config)
            cur = _fakesnow_connect("RAW_DEMO").cursor()
            assert cur.execute("select count(*) from RAW_DEMO.COMPANY").fetchone()[0] == 2


def test_a_failed_replay_is_a_tool_failure_naming_the_connector(tmp_path):
    connectors_dir, config = _project(tmp_path)
    (connectors_dir / "demo" / "fixtures" / "company.jsonl").write_text("not json\n")
    with snowflake_emulation(tmp_path / "work") as target:
        with pytest.raises(Failure) as failed:
            replay_fixtures(target, connectors_dir, config)
    assert failed.value.code == ExitCode.TOOL_FAILED
    assert failed.value.message.startswith("replaying connector demo failed: ")


@pytest.mark.docker
@pytest.mark.skipif(not docker_available(), reason="docker not reachable")
def test_replay_into_postgres_lands_raw_tables(tmp_path):
    connectors_dir, config = _project(tmp_path)
    with disposable_postgres("acme") as target:
        for _ in range(2):
            assert replay_fixtures(target, connectors_dir, config)["demo"] == ["company"]
            with _pg_connect(target) as conn:
                assert conn.execute("select count(*) from raw_demo.company").fetchone() == (2,)


def test_local_build_can_query_a_recorded_json_column_alongside_legacy_rows(tmp_path):
    connectors_dir, config = _project(tmp_path)
    fixtures = connectors_dir / "demo" / "fixtures"
    (fixtures / "ticket.jsonl").write_text('{"_raw": {"tags": ["open"]}}\n')
    (fixtures / "ticket.schema.json").write_text(
        json.dumps(
            {
                "tables": [
                    {
                        "name": "tickets",
                        "write_disposition": "append",
                        "columns": {"_raw": {"name": "_raw", "data_type": "json"}},
                    }
                ],
                "max_table_nesting": 0,
            }
        )
    )
    with snowflake_emulation(tmp_path) as target:
        assert replay_fixtures(target, connectors_dir, config)["demo"] == ["company", "tickets"]
        cur = _fakesnow_connect("RAW_DEMO").cursor()
        assert cur.execute("select _raw:tags[0]::string from tickets").fetchone() == ("open",)
