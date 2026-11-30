import importlib.util
import sys
from pathlib import Path

import pytest

from vecten.deploy.azure import ship
from vecten.deploy.azure.arm import Arm
from vecten_shared.output import ExitCode, Failure
from vecten_shared.storage.azure import AzureBlobStore


def _load(name: str, path: Path):
    if name not in sys.modules:
        spec = importlib.util.spec_from_file_location(name, path)
        module = importlib.util.module_from_spec(spec)
        sys.modules[name] = module
        spec.loader.exec_module(module)
    return sys.modules[name]


arm_fakes = _load("vecten_tests_azure_arm_fake", Path(__file__).with_name("azure_arm_fake.py"))
data_fakes = _load(
    "vecten_shared_tests_azure_fakes",
    Path(__file__).parents[2] / "vecten-shared" / "tests" / "azure_fakes.py",
)

VM = (
    "/subscriptions/s/resourceGroups/vecten-acme-prod"
    "/providers/Microsoft.Compute/virtualMachines/vecten-acme-prod-main"
)
CLIENT = "00000000-0000-0000-0000-0000000000c1"
COMMIT = "c" * 40


@pytest.fixture
def fakes(monkeypatch):
    data = data_fakes.FakeAzure()
    data.container("vteenv", "env")
    arm = arm_fakes.FakeArm().install_with(monkeypatch, data)
    arm.add(
        VM,
        {
            "location": "polandcentral",
            "identity": {
                "type": "UserAssigned",
                "userAssignedIdentities": {
                    "/subscriptions/s/.../vecten-acme-prod-main": {
                        "principalId": "p",
                        "clientId": CLIENT,
                    }
                },
            },
        },
    )
    monkeypatch.setattr(ship, "sleep", lambda seconds: None)
    return arm, data


def vm_runs(arm, data, state="Succeeded", exit_code=0, stderr=b""):
    """Make every run command finish with `state`, writing `stderr` to its error blob."""
    seen = []

    def finish(path, body):
        properties = body["properties"]
        seen.append(body)
        err = properties["errorBlobUri"].split("/env/", 1)[1]
        data.container("vteenv", "env")[err] = stderr
        properties["instanceView"] = {"executionState": state, "exitCode": exit_code}

    arm.on_run_command = finish
    return seen


def run(script="echo hi", prefix="platform", **kwargs):
    return ship.run_command(
        Arm(sleep=lambda s: None),
        AzureBlobStore("vteenv", "env", ""),
        VM,
        "polandcentral",
        CLIENT,
        prefix,
        "ship-main",
        script,
        **kwargs,
    )


def test_the_host_identity_comes_from_the_vm(fakes):
    arm, _ = fakes
    assert ship.host_client_id(Arm(sleep=lambda s: None), VM) == CLIENT


def test_a_vm_without_exactly_one_identity_refuses(fakes):
    arm, _ = fakes
    arm.get(VM)["identity"]["userAssignedIdentities"] = {}
    with pytest.raises(Failure) as exc:
        ship.host_client_id(Arm(sleep=lambda s: None), VM)
    assert exc.value.code == ExitCode.TOOL_FAILED and "identity" in exc.value.message


def test_a_run_command_writes_its_output_under_the_hosts_prefix_and_is_removed(fakes):
    arm, data = fakes
    seen = vm_runs(arm, data, stderr=b"vecten agent volume: v1\n")
    result = run()
    (body,) = seen
    properties = body["properties"]
    assert properties["source"] == {"script": "echo hi"}
    assert properties["outputBlobUri"].startswith(
        "https://vteenv.blob.core.windows.net/env/platform/runs/vecten-ship-main-"
    )
    assert properties["outputBlobManagedIdentity"] == {"clientId": CLIENT}
    assert properties["errorBlobManagedIdentity"] == {"clientId": CLIENT}
    assert properties["timeoutInSeconds"] == 1800
    assert properties["asyncExecution"] is False
    assert result == ship.Execution("Succeeded", 0, "vecten agent volume: v1\n")
    (deleted,) = arm.writes("DELETE")
    assert deleted.startswith(f"{VM}/runCommands/vecten-ship-main-")
    assert not [k for k in arm.resources if "/runcommands/" in k]


def test_protected_parameters_reach_the_command_and_never_its_script(fakes):
    arm, data = fakes
    seen = vm_runs(arm, data)
    run(protected={"VECTEN_DUMP_URLS": '{"a": "https://x?sig=SECRET"}'}, timeout=14400)
    (body,) = seen
    properties = body["properties"]
    assert properties["protectedParameters"] == [
        {"name": "VECTEN_DUMP_URLS", "value": '{"a": "https://x?sig=SECRET"}'}
    ]
    assert "SECRET" not in properties["source"]["script"]
    assert properties["timeoutInSeconds"] == 14400


def test_an_earlier_vecten_command_still_running_is_waited_for(fakes, monkeypatch):
    arm, data = fakes
    vm_runs(arm, data)
    busy = arm.add(
        f"{VM}/runCommands/vecten-ship-main-1",
        {"properties": {"instanceView": {"executionState": "Running"}}},
    )
    waits = []

    def pause(seconds):
        waits.append(seconds)
        busy["properties"]["instanceView"]["executionState"] = "Succeeded"

    monkeypatch.setattr(ship, "sleep", pause)
    run()
    assert waits, "the second command waited for the first"


def test_the_ship_script_fetches_the_bundle_with_the_hosts_identity():
    script = ship.ship_script(
        "https://vteenv.blob.core.windows.net/env/bundles/main/c.tar.gz", CLIENT, COMMIT
    )
    assert "cloud-init status --wait" in script
    assert (
        f"client_id={CLIENT}" in script and "resource=https%3A%2F%2Fstorage.azure.com%2F" in script
    )
    assert "Authorization: Bearer" in script and "x-ms-version: 2023-11-03" in script
    assert f"/opt/vecten/releases/{COMMIT}/.vecten/ship/apply.py ship --release" in script
    # Run Command runs scripts under sh.
    assert "[[" not in script and "function " not in script


def test_ship_host_uploads_runs_and_polls(fakes, monkeypatch, tmp_path):
    from vecten_shared.provider.environment import EnvironmentOutputs

    arm, data = fakes
    vm_runs(arm, data)
    polled = []
    monkeypatch.setattr(ship, "poll", lambda url, window, healthy: polled.append(url) or True)
    outputs = EnvironmentOutputs.model_validate(
        {
            "environment": "prod",
            "region": "polandcentral",
            "hosts": {
                "main": {
                    "instance_id": VM,
                    "public_ip": "203.0.113.1",
                    "components": ["platform", "mcp"],
                    "hostnames": ["airflow.data.acme.com", "mcp.data.acme.com"],
                }
            },
            "setup_host": "main",
            "bucket": "az://vteenv/env",
            "secret_prefix": "kvexample0001",
            "postgres": {},
        }
    )
    bundle = tmp_path / "main.tar.gz"
    bundle.write_bytes(b"bundle")
    volumes = ship.ship_host(outputs, "main", bundle, COMMIT, CLIENT)
    assert data.container("vteenv", "env")[f"bundles/main/{COMMIT}.tar.gz"] == b"bundle"
    assert polled == [
        "https://airflow.data.acme.com/api/v2/monitor/health",
        "https://mcp.data.acme.com/health",
    ]
    assert volumes == []


def _outputs():
    from vecten_shared.provider.environment import EnvironmentOutputs

    return EnvironmentOutputs.model_validate(
        {
            "environment": "prod",
            "region": "polandcentral",
            "hosts": {
                "main": {
                    "instance_id": VM,
                    "public_ip": "203.0.113.1",
                    "components": ["platform", "mcp"],
                    "hostnames": ["airflow.data.acme.com", "mcp.data.acme.com"],
                }
            },
            "setup_host": "main",
            "bucket": "az://vteenv/env",
            "secret_prefix": "kvexample0001",
            "postgres": {},
        }
    )


def test_a_failed_agent_run_reports_its_line(fakes, tmp_path):
    arm, data = fakes
    vm_runs(
        arm,
        data,
        state="Failed",
        exit_code=1,
        stderr=b"noise\nvecten agent ship: compose up failed\n",
    )
    bundle = tmp_path / "main.tar.gz"
    bundle.write_bytes(b"bundle")
    with pytest.raises(Failure) as exc:
        ship.ship_host(_outputs(), "main", bundle, COMMIT, CLIENT)
    assert exc.value.code == ExitCode.TOOL_FAILED
    assert "vecten agent ship: compose up failed" in exc.value.message
    assert "noise" not in exc.value.message


def test_a_failed_poll_rolls_back(fakes, monkeypatch, tmp_path):
    arm, data = fakes
    seen = vm_runs(arm, data)
    monkeypatch.setattr(ship, "poll", lambda url, window, healthy: False)
    bundle = tmp_path / "main.tar.gz"
    bundle.write_bytes(b"bundle")
    with pytest.raises(Failure) as exc:
        ship.ship_host(_outputs(), "main", bundle, COMMIT, CLIENT)
    assert exc.value.details["rolled_back"] is True
    assert "apply.py rollback" in seen[-1]["properties"]["source"]["script"]


def _standard():
    from vecten_shared.provider.environment import EnvironmentOutputs

    raw = _outputs().model_dump()
    raw["postgres"] = {
        "state": {
            "host": "vecten-acme-prod-state-abcdef.postgres.database.azure.com",
            "port": 5432,
            "databases": ["airflow", "mcp_state"],
            "master_secret": "SETUP_STATE_ADMIN_PASSWORD",
        },
        "warehouse": {
            "host": "vecten-acme-prod-warehouse-abcdef.postgres.database.azure.com",
            "port": 5432,
            "databases": ["warehouse"],
            "master_secret": "SETUP_WAREHOUSE_ADMIN_PASSWORD",
        },
    }
    return EnvironmentOutputs.model_validate(raw)


SERVERS = (
    "/subscriptions/s/resourceGroups/vecten-acme-prod"
    "/providers/Microsoft.DBforPostgreSQL/flexibleServers"
)


@pytest.fixture
def dumping(fakes):
    import json
    from datetime import UTC, datetime

    arm, data = fakes
    data.container("vtbbackups", "backups")
    for key in ("state", "warehouse"):
        arm.add(f"{SERVERS}/vecten-acme-prod-{key}-abcdef")
    seen = []

    def vm_dumps(path, body):
        properties = body["properties"]
        seen.append(body)
        urls = json.loads(properties["protectedParameters"][0]["value"])
        for name, url in urls.items():
            blob = url.split("/backups/", 1)[1].split("?", 1)[0]
            data.container("vtbbackups", "backups")[blob] = f"dump {name}".encode()
        err = properties["errorBlobUri"].split("/env/", 1)[1]
        data.container("vteenv", "env")[err] = b""
        properties["instanceView"] = {"executionState": "Succeeded", "exitCode": 0}

    arm.on_run_command = vm_dumps
    now = datetime(2026, 11, 30, 12, 0, tzinfo=UTC)
    paths = {key: f"{SERVERS}/vecten-acme-prod-{key}-abcdef" for key in ("state", "warehouse")}
    return arm, data, seen, now, paths


def dumps(outputs, now, paths, **kwargs):
    created, absent = [], []
    names = ship.final_dumps(
        outputs,
        "acme",
        "prod",
        now,
        "vtbbackups",
        CLIENT,
        paths,
        on_created=created.append,
        absent=absent,
        **kwargs,
    )
    return names, created, absent


def test_each_database_is_dumped_through_a_write_only_sas_of_its_own(dumping):
    import json

    arm, data, seen, now, paths = dumping
    names, created, absent = dumps(_standard(), now, paths)
    stamp = "acme/prod/20261130T120000Z"
    assert (
        names
        == created
        == [
            f"az://vtbbackups/backups/{stamp}/state-airflow.dump",
            f"az://vtbbackups/backups/{stamp}/state-mcp_state.dump",
            f"az://vtbbackups/backups/{stamp}/warehouse-warehouse.dump",
        ]
    )
    assert absent == []
    (body,) = seen
    properties = body["properties"]
    urls = json.loads(properties["protectedParameters"][0]["value"])
    assert sorted(urls) == [
        "state-airflow.dump",
        "state-mcp_state.dump",
        "warehouse-warehouse.dump",
    ]
    for name, url in urls.items():
        query = dict(part.split("=", 1) for part in url.split("?", 1)[1].split("&"))
        assert query["sp"] == "cw" and query["sr"] == "b", name
        assert url.split("?")[0].endswith(f"/backups/{stamp}/{name}")
    assert "sig=" not in properties["source"]["script"]
    assert "apply.py dump" in properties["source"]["script"]
    assert properties["timeoutInSeconds"] == ship.DUMP_TIMEOUT_SECONDS
    assert data.delegation_keys and data.delegation_keys[0][0] == "vtbbackups"


def test_a_failed_dump_refuses_and_names_the_agents_line(dumping):
    arm, data, seen, now, paths = dumping

    def fails(path, body):
        err = body["properties"]["errorBlobUri"].split("/env/", 1)[1]
        data.container("vteenv", "env")[err] = (
            b"vecten agent dump: pg_dump of warehouse on the warehouse instance failed (exit 1)\n"
        )
        body["properties"]["instanceView"] = {"executionState": "Failed", "exitCode": 1}

    arm.on_run_command = fails
    with pytest.raises(Failure) as exc:
        dumps(_standard(), now, paths)
    assert exc.value.code == ExitCode.REFUSED
    assert "pg_dump of warehouse on the warehouse instance failed" in exc.value.message
    assert "sig=" not in exc.value.message


def test_a_dump_that_wrote_nothing_refuses(dumping):
    arm, data, seen, now, paths = dumping
    original = arm.on_run_command

    def loses_one(path, body):
        original(path, body)
        data.container("vtbbackups", "backups").pop(
            "acme/prod/20261130T120000Z/warehouse-warehouse.dump"
        )

    arm.on_run_command = loses_one
    with pytest.raises(Failure) as exc:
        dumps(_standard(), now, paths)
    assert exc.value.code == ExitCode.REFUSED and "warehouse-warehouse.dump" in exc.value.message


def test_a_dropped_server_is_absent_and_not_dumped(dumping):
    import json

    arm, data, seen, now, paths = dumping
    arm.resources.pop(paths["warehouse"].lower())
    names, created, absent = dumps(_standard(), now, paths)
    assert absent == ["vecten-acme-prod-warehouse-abcdef"]
    assert all("warehouse-warehouse" not in n for n in names)
    urls = json.loads(seen[0]["properties"]["protectedParameters"][0]["value"])
    assert sorted(urls) == ["state-airflow.dump", "state-mcp_state.dump"]
