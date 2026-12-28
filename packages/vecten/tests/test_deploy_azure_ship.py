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
        assert spec is not None and spec.loader is not None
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
    # Provisioning completes as the script starts; the instance view is polled for the end.
    assert properties["asyncExecution"] is True
    assert result == ship.Execution("Succeeded", 0, "vecten agent volume: v1\n")
    assert not [k for k in data.container("vteenv", "env") if "/runs/" in k]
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
        "https://vteenv.blob.core.windows.net/env/bundles/main/c.tar.gz", CLIENT, COMMIT, "inv1"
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


def test_preparation_runs_under_the_hosts_lock_before_anything_ships(fakes, tmp_path):
    arm, data = fakes
    seen = vm_runs(arm, data)
    bundle = tmp_path / "main.tar.gz"
    bundle.write_bytes(b"bundle")

    def prepare():
        with pytest.raises(Failure) as exc:
            with ship.host_lock(AzureBlobStore("vteenv", "env", ""), "main", "another ship"):
                pass
        assert "main" in exc.value.message
        raise Failure(ExitCode.TOOL_FAILED, "no secret store")

    with pytest.raises(Failure, match="no secret store"):
        ship.ship_host(_outputs(), "main", bundle, COMMIT, CLIENT, prepare=prepare)
    assert seen == [] and f"bundles/main/{COMMIT}.tar.gz" not in data.container("vteenv", "env")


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
            f"az://vtbbackups/backups/{stamp}/state-roles.sql",
            f"az://vtbbackups/backups/{stamp}/warehouse-roles.sql",
            f"az://vtbbackups/backups/{stamp}/warehouse-warehouse.dump",
        ]
    )
    assert absent == []
    (body,) = seen
    properties = body["properties"]
    urls = json.loads(properties["protectedParameters"][0]["value"])
    # The grants a dump holds name roles, which only the instance's roles file carries.
    assert sorted(urls) == [
        "state-airflow.dump",
        "state-mcp_state.dump",
        "state-roles.sql",
        "warehouse-roles.sql",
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
    assert sorted(urls) == ["state-airflow.dump", "state-mcp_state.dump", "state-roles.sql"]


def test_a_command_whose_create_fails_is_still_removed(fakes):
    arm, data = fakes
    original = arm._put

    def refuse(request, path, key, body):
        if "/runcommands/" in key:
            arm.resources[key] = {"id": path, "name": path.rsplit("/", 1)[-1]}
            return arm_fakes._response(request, 400, {"error": {"code": "BadRequest"}})
        return original(request, path, key, body)

    arm._put = refuse
    with pytest.raises(Failure):
        run()
    assert arm.writes("DELETE") and not [k for k in arm.resources if "/runcommands/" in k]


def test_an_unready_vm_agent_is_waited_for(fakes, monkeypatch):
    arm, data = fakes
    vm_runs(arm, data)
    original = arm._put
    refused = {"left": 2}

    def not_ready(request, path, key, body):
        if "/runcommands/" in key and refused["left"]:
            refused["left"] -= 1
            return arm_fakes._response(
                request, 400, {"error": {"code": "VMAgentStatusCommunicationError"}}
            )
        return original(request, path, key, body)

    arm._put = not_ready
    assert run().state == "Succeeded"
    assert refused["left"] == 0


def test_a_command_that_vanishes_ends_the_run(fakes):
    arm, data = fakes

    def vanish(path, body):
        body["properties"]["instanceView"] = {"executionState": "Running"}

    arm.on_run_command = vanish
    original = arm.send
    polls = {"n": 0}

    def gone(request, **kwargs):
        if (
            request.method == "GET"
            and "/runCommands/" in request.url
            and "instanceView" in request.url
        ):
            polls["n"] += 1
            if polls["n"] > 1:
                return arm_fakes._response(request, 404, {"error": {"code": "NotFound"}})
        return original(request, **kwargs)

    arm.send = gone
    with pytest.raises(Failure) as exc:
        run()
    assert "no longer" in exc.value.message
    assert polls["n"] == 2


def test_a_rollback_that_raises_still_reports_the_health_failure(fakes, monkeypatch, tmp_path):
    arm, data = fakes
    vm_runs(arm, data)
    monkeypatch.setattr(ship, "poll", lambda url, window, healthy: False)
    calls = {"n": 0}
    real = ship.run_command

    def second_fails(*args, **kwargs):
        calls["n"] += 1
        if calls["n"] == 2:
            raise Failure(
                ExitCode.TOOL_FAILED,
                "Azure PUT Microsoft.Compute/virtualMachines/runCommands failed: HTTP 500",
            )
        return real(*args, **kwargs)

    monkeypatch.setattr(ship, "run_command", second_fails)
    bundle = tmp_path / "main.tar.gz"
    bundle.write_bytes(b"bundle")
    with pytest.raises(Failure) as exc:
        ship.ship_host(_outputs(), "main", bundle, COMMIT, CLIENT)
    assert "did not answer healthy" in exc.value.message
    assert "rollback could not be sent" in exc.value.message
    assert exc.value.details["rolled_back"] is False


def test_nothing_to_dump_needs_no_setup_vm(dumping):
    arm, data, seen, now, paths = dumping
    for path in paths.values():
        arm.resources.pop(path.lower())
    arm.resources.pop(VM.lower())
    names, created, absent = dumps(_standard(), now, paths)
    assert names == [] and len(absent) == 2 and seen == []


def test_a_setup_vm_that_is_gone_refuses_by_name(dumping):
    arm, data, seen, now, paths = dumping
    arm.resources.pop(VM.lower())
    with pytest.raises(Failure) as exc:
        dumps(_standard(), now, paths)
    assert exc.value.code == ExitCode.REFUSED
    assert "vecten-acme-prod-main" in exc.value.message and "no longer exists" in exc.value.message


def test_a_destroy_stopped_after_the_vms_went_refuses_without_the_environments_account(dumping):
    arm, data, seen, now, paths = dumping
    arm.resources.pop(VM.lower())
    data.blobs.pop(("vteenv", "env"))
    with pytest.raises(Failure) as exc:
        dumps(_standard(), now, paths)
    assert exc.value.code == ExitCode.REFUSED
    assert "no longer exists" in exc.value.message and "nothing was destroyed" in exc.value.message
    assert "--delete-data prod" in exc.value.message
    assert not [url for _, url, _ in data.calls if "vteenv" in url]


def test_a_dump_that_cannot_run_exits_4(dumping):
    arm, data, seen, now, paths = dumping
    original = arm._put

    def refuse(request, path, key, body):
        if "/runcommands/" in key:
            return arm_fakes._response(request, 400, {"error": {"code": "BadRequest"}})
        return original(request, path, key, body)

    arm._put = refuse
    with pytest.raises(Failure) as exc:
        dumps(_standard(), now, paths)
    assert exc.value.code == ExitCode.REFUSED and "nothing was destroyed" in exc.value.message


def test_an_empty_dump_counts_as_missing(dumping):
    arm, data, seen, now, paths = dumping
    original = arm.on_run_command

    def empty(path, body):
        original(path, body)
        data.container("vtbbackups", "backups")["acme/prod/20261130T120000Z/state-airflow.dump"] = (
            b""
        )

    arm.on_run_command = empty
    with pytest.raises(Failure) as exc:
        dumps(_standard(), now, paths)
    assert "state-airflow.dump" in exc.value.message


def test_dump_links_take_https_only(dumping):
    import json

    arm, data, seen, now, paths = dumping
    dumps(_standard(), now, paths)
    urls = json.loads(seen[0]["properties"]["protectedParameters"][0]["value"])
    assert all("spr=https" in url for url in urls.values())


# One ship or dump per host at a time: a lease on locks/<host>, held through the poll and rollback

LOCK = ("vteenv", "env", "locks/main")


def test_a_host_another_run_holds_is_waited_for_then_refused_untouched(fakes, tmp_path):
    arm, data = fakes
    seen = vm_runs(arm, data)
    other = AzureBlobStore("vteenv", "env", "").exclusive(
        "locks/main",
        60,
        {"holder": "ship of abc by workflow run 7", "since": "2026-11-30T09:00:00Z"},
    )
    assert other.acquire()
    bundle = tmp_path / "main.tar.gz"
    bundle.write_bytes(b"bundle")
    with pytest.raises(Failure) as exc:
        ship.ship_host(_outputs(), "main", bundle, COMMIT, CLIENT)
    assert exc.value.code == ExitCode.TOOL_FAILED
    assert "ship of abc by workflow run 7" in exc.value.message
    assert seen == []
    assert f"bundles/main/{COMMIT}.tar.gz" not in data.container("vteenv", "env")
    assert other.release()


def test_the_host_stays_locked_through_the_poll_and_the_rollback(fakes, monkeypatch, tmp_path):
    arm, data = fakes
    held_at = []
    vm_runs(arm, data)
    finish = arm.on_run_command

    def runs(path, body):
        held_at.append(("command", LOCK in data.lease_ids))
        finish(path, body)

    arm.on_run_command = runs

    def poll(url, window, healthy):
        held_at.append(("poll", LOCK in data.lease_ids))
        return False

    monkeypatch.setattr(ship, "poll", poll)
    bundle = tmp_path / "main.tar.gz"
    bundle.write_bytes(b"bundle")
    with pytest.raises(Failure) as exc:
        ship.ship_host(_outputs(), "main", bundle, COMMIT, CLIENT)
    assert exc.value.details["rolled_back"] is True
    assert held_at == [("command", True), ("poll", True), ("command", True)]
    assert LOCK not in data.lease_ids


def test_the_final_dump_holds_the_setup_host(dumping):
    arm, data, seen, now, paths = dumping
    original = arm.on_run_command
    held = []

    def dumps_on_vm(path, body):
        held.append(LOCK in data.lease_ids)
        original(path, body)

    arm.on_run_command = dumps_on_vm
    dumps(_standard(), now, paths)
    assert held == [True] and LOCK not in data.lease_ids


def test_two_commands_of_one_label_in_one_second_get_their_own_names(fakes, monkeypatch):
    arm, data = fakes
    vm_runs(arm, data)
    monkeypatch.setattr(ship.time, "time", lambda: 1796026925.0)
    run()
    run()
    created = [
        path
        for method, path, body in arm.calls
        if method == "PUT" and "/runcommands/" in path.lower()
    ]
    assert len(created) == 2 and created[0] != created[1]


def test_the_bundle_download_is_retried_while_the_vms_role_reaches_blob(tmp_path, monkeypatch):
    import io
    import os
    import subprocess
    import tarfile

    monkeypatch.setattr(ship, "RELEASES", str(tmp_path / "releases"))
    monkeypatch.setattr(ship, "INCOMING", str(tmp_path / "incoming"))
    monkeypatch.setattr(ship, "DOWNLOAD_RETRY_SECONDS", 0)
    archive = tmp_path / "bundle.tar.gz"
    with tarfile.open(archive, "w:gz") as tar:
        agent = b"import sys; print('agent ran', sys.argv[1:])\n"
        info = tarfile.TarInfo(".vecten/ship/apply.py")
        info.size = len(agent)
        tar.addfile(info, io.BytesIO(agent))
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    state = tmp_path / "downloads"
    # Instance metadata answers at once; Blob refuses the first two downloads with 403.
    (bin_dir / "curl").write_text(
        "#!/bin/sh\n"
        'case "$*" in *Metadata:true*) echo \'{"access_token": "t"}\'; exit 0;; esac\n'
        f'n=$(cat {state} 2>/dev/null || echo 0); n=$((n + 1)); echo "$n" > {state}\n'
        '[ "$n" -ge 3 ] || exit 22\n'
        'while [ "$#" -gt 0 ]; do [ "$1" = -o ] && out=$2; shift; done\n'
        f'cp {archive} "$out"\n'
    )
    (bin_dir / "curl").chmod(0o755)
    monkeypatch.setattr(ship, "INVOCATION_FILE", str(tmp_path / "ship-invocation"))
    monkeypatch.setattr(ship, "HOST_LOCK_FILE", str(tmp_path / "ship.lock"))
    script = ship.ship_script(
        "https://vteenv.blob.core.windows.net/env/b.tar.gz", CLIENT, COMMIT, "inv1"
    )
    done = subprocess.run(
        ["sh", "-c", script],
        capture_output=True,
        text=True,
        env={**os.environ, "PATH": f"{bin_dir}:{os.environ['PATH']}"},
    )
    assert done.returncode == 0, done.stderr
    assert "agent ran" in done.stdout and state.read_text().strip() == "3"
    assert (tmp_path / "ship-invocation").read_text() == "inv1\n"


def test_a_download_that_never_succeeds_fails_naming_the_step(tmp_path, monkeypatch):
    import os
    import subprocess

    monkeypatch.setattr(ship, "RELEASES", str(tmp_path / "releases"))
    monkeypatch.setattr(ship, "INCOMING", str(tmp_path / "incoming"))
    monkeypatch.setattr(ship, "DOWNLOAD_RETRY_SECONDS", 0)
    monkeypatch.setattr(ship, "DOWNLOAD_ATTEMPTS", 3)
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (bin_dir / "curl").write_text("#!/bin/sh\nexit 22\n")
    (bin_dir / "curl").chmod(0o755)
    monkeypatch.setattr(ship, "INVOCATION_FILE", str(tmp_path / "ship-invocation"))
    monkeypatch.setattr(ship, "HOST_LOCK_FILE", str(tmp_path / "ship.lock"))
    script = ship.ship_script(
        "https://vteenv.blob.core.windows.net/env/b.tar.gz", CLIENT, COMMIT, "inv1"
    )
    done = subprocess.run(
        ["sh", "-c", script],
        capture_output=True,
        text=True,
        env={**os.environ, "PATH": f"{bin_dir}:{os.environ['PATH']}"},
    )
    assert done.returncode == 1 and "vecten ship: download failed" in done.stderr


def test_a_ship_that_lost_the_host_during_its_poll_never_rolls_back_the_next_one(
    fakes, monkeypatch, tmp_path
):
    arm, data = fakes
    seen = vm_runs(arm, data)
    newer = "b" * 40
    polls = []

    def poll(url, window, healthy):
        polls.append(url)
        if len(polls) == 1:
            # A's lease lapses mid-poll, and B claims the host and ships a newer release.
            del data.lease_ids[LOCK]
            data.leases[("vteenv", "env")].discard("locks/main")
            later = tmp_path / "b.tar.gz"
            later.write_bytes(b"newer")
            ship.ship_host(_outputs(), "main", later, newer, CLIENT)
            return False
        return True

    monkeypatch.setattr(ship, "poll", poll)
    bundle = tmp_path / "main.tar.gz"
    bundle.write_bytes(b"bundle")
    with pytest.raises(Failure) as exc:
        ship.ship_host(_outputs(), "main", bundle, COMMIT, CLIENT)
    assert exc.value.details["rolled_back"] is False
    assert "nothing was rolled back" in exc.value.message
    scripts = [body["properties"]["source"]["script"] for body in seen]
    assert not any("apply.py rollback" in script for script in scripts)
    assert [newer in script for script in scripts] == [False, True]
    assert LOCK not in data.lease_ids


@pytest.mark.parametrize(
    ("current", "recorded", "rolls_back"),
    [
        (COMMIT, "inv-a", True),
        ("b" * 40, "inv-b", False),
        # A retry of the same commit after A's last lease check records its own invocation.
        (COMMIT, "inv-b", False),
        (COMMIT, None, False),
    ],
)
def test_the_rollback_runs_only_while_the_host_runs_this_ships_release(
    tmp_path, monkeypatch, current, recorded, rolls_back
):
    import os
    import subprocess

    releases = tmp_path / "releases"
    marker = tmp_path / "ship-invocation"
    monkeypatch.setattr(ship, "RELEASES", str(releases))
    monkeypatch.setattr(ship, "INVOCATION_FILE", str(marker))
    monkeypatch.setattr(ship, "HOST_LOCK_FILE", str(tmp_path / "ship.lock"))
    for commit in (COMMIT, "b" * 40):
        agent = releases / commit / ".vecten" / "ship" / "apply.py"
        agent.parent.mkdir(parents=True)
        agent.write_text(f"print('rolled back from {commit[:4]}')\n")
    (releases / "current").symlink_to(releases / current)
    if recorded:
        marker.write_text(recorded + "\n")
    done = subprocess.run(
        ["sh", "-c", ship.rollback_script(COMMIT, "inv-a")],
        capture_output=True,
        text=True,
        env=os.environ,
    )
    if rolls_back:
        assert done.returncode == 0 and f"rolled back from {COMMIT[:4]}" in done.stdout
    else:
        assert done.returncode == 3 and "another ship" in done.stderr and done.stdout == ""


def test_a_successful_ship_records_its_invocation_and_its_rollback_names_the_same(
    fakes, monkeypatch, tmp_path
):
    arm, data = fakes
    seen = vm_runs(arm, data)
    monkeypatch.setattr(ship, "poll", lambda url, window, healthy: False)
    bundle = tmp_path / "main.tar.gz"
    bundle.write_bytes(b"bundle")
    with pytest.raises(Failure):
        ship.ship_host(_outputs(), "main", bundle, COMMIT, CLIENT)
    ship_run, rollback = (body["properties"]["source"]["script"] for body in seen)
    recorded = [ln for ln in ship_run.splitlines() if ln.startswith("printf")]
    (invocation,) = [ln.split()[2] for ln in recorded]
    assert f"= {invocation} ]" in rollback and "apply.py rollback" in rollback


# The VM-local lock: a rollback's check and its change, and a ship's release change and its
# marker, never interleave.

SLOW_AGENT = """import os, shutil, sys, time
here = os.path.abspath(__file__)
releases = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(here))))
log = os.path.join(os.path.dirname(releases), "agent.log")
def point(link, target):
    tmp = link + ".new"
    if os.path.lexists(tmp):
        os.remove(tmp)
    os.symlink(target, tmp)
    os.replace(tmp, link)
with open(log, "a") as out:
    out.write(sys.argv[1] + " start\\n")
time.sleep(float(os.environ.get("AGENT_SECONDS", "0")))
current = os.path.join(releases, "current")
previous = os.path.join(releases, "previous")
if sys.argv[1] == "ship":
    # As the agent's swap(): the old release becomes previous, then every other one goes.
    new, old = os.path.realpath(sys.argv[3]), os.path.realpath(current)
    if old != new:
        point(previous, old)
    point(current, new)
    keep = {new, os.path.realpath(previous)}
    for name in os.listdir(releases):
        path = os.path.join(releases, name)
        if not os.path.islink(path) and os.path.isdir(path) and os.path.realpath(path) not in keep:
            shutil.rmtree(path)
else:
    point(current, os.path.realpath(os.path.join(releases, "previous")))
with open(log, "a") as out:
    out.write(sys.argv[1] + " end\\n")
"""


def _host(tmp_path, monkeypatch):
    import io
    import tarfile

    releases = tmp_path / "releases"
    monkeypatch.setattr(ship, "RELEASES", str(releases))
    monkeypatch.setattr(ship, "INCOMING", str(tmp_path / "incoming"))
    monkeypatch.setattr(ship, "INVOCATION_FILE", str(tmp_path / "ship-invocation"))
    monkeypatch.setattr(ship, "HOST_LOCK_FILE", str(tmp_path / "ship.lock"))
    older = "0" * 40
    for commit in (older, COMMIT):
        agent = releases / commit / ".vecten" / "ship" / "apply.py"
        agent.parent.mkdir(parents=True)
        agent.write_text(SLOW_AGENT)
    (releases / "previous").symlink_to(releases / older)
    (releases / "current").symlink_to(releases / COMMIT)
    (tmp_path / "ship-invocation").write_text("inv-a\n")
    archive = tmp_path / "bundle.tar.gz"
    with tarfile.open(archive, "w:gz") as tar:
        info = tarfile.TarInfo(".vecten/ship/apply.py")
        info.size = len(SLOW_AGENT.encode())
        tar.addfile(info, io.BytesIO(SLOW_AGENT.encode()))
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (bin_dir / "curl").write_text(
        "#!/bin/sh\n"
        'case "$*" in *Metadata:true*) echo \'{"access_token": "t"}\'; exit 0;; esac\n'
        'while [ "$#" -gt 0 ]; do [ "$1" = -o ] && out=$2; shift; done\n'
        f'cp {archive} "$out"\n'
    )
    (bin_dir / "curl").chmod(0o755)
    return releases, bin_dir


def _start(script, bin_dir, seconds):
    import os
    import subprocess

    env = {**os.environ, "PATH": f"{bin_dir}:{os.environ['PATH']}", "AGENT_SECONDS": seconds}
    return subprocess.Popen(
        ["sh", "-c", script], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=env
    )


def test_a_rollback_waiting_on_a_same_commit_retry_finds_the_retry_and_leaves_it(
    tmp_path, monkeypatch
):
    import time

    releases, bin_dir = _host(tmp_path, monkeypatch)
    url = "https://vteenv.blob.core.windows.net/env/b.tar.gz"
    retry = _start(ship.ship_script(url, CLIENT, COMMIT, "inv-b"), bin_dir, "1.5")
    while not (tmp_path / "agent.log").exists():
        time.sleep(0.05)
    # A's rollback starts while B's retry holds the host and has not yet recorded itself.
    rollback = _start(ship.rollback_script(COMMIT, "inv-a"), bin_dir, "0")
    retry_err = retry.communicate(timeout=30)[1]
    rollback_err = rollback.communicate(timeout=30)[1]
    assert retry.returncode == 0, retry_err
    assert rollback.returncode == 3 and "another ship" in rollback_err
    assert (tmp_path / "agent.log").read_text().split("\n")[:-1] == ["ship start", "ship end"]
    assert (releases / "current").resolve() == (releases / COMMIT).resolve()
    assert (tmp_path / "ship-invocation").read_text() == "inv-b\n"


def test_a_retry_waiting_on_a_rollback_runs_after_it_and_stays(tmp_path, monkeypatch):
    import time

    releases, bin_dir = _host(tmp_path, monkeypatch)
    rollback = _start(ship.rollback_script(COMMIT, "inv-a"), bin_dir, "1.5")
    while not (tmp_path / "agent.log").exists():
        time.sleep(0.05)
    url = "https://vteenv.blob.core.windows.net/env/b.tar.gz"
    retry = _start(ship.ship_script(url, CLIENT, COMMIT, "inv-b"), bin_dir, "0")
    rollback_err = rollback.communicate(timeout=30)[1]
    retry_err = retry.communicate(timeout=30)[1]
    assert rollback.returncode == 0, rollback_err
    assert retry.returncode == 0, retry_err
    assert (tmp_path / "agent.log").read_text().split("\n")[:-1] == [
        "rollback start",
        "rollback end",
        "ship start",
        "ship end",
    ]
    assert (releases / "current").resolve() == (releases / COMMIT).resolve()
    assert (tmp_path / "ship-invocation").read_text() == "inv-b\n"


def test_a_ship_waiting_on_another_commits_ship_unpacks_only_once_it_holds_the_host(
    tmp_path, monkeypatch
):
    import time

    releases, bin_dir = _host(tmp_path, monkeypatch)
    first, second = "a" * 40, "d" * 40
    url = "https://vteenv.blob.core.windows.net/env/b.tar.gz"
    ship_a = _start(ship.ship_script(url, CLIENT, first, "inv-a2"), bin_dir, "1.5")
    while not (tmp_path / "agent.log").exists():
        time.sleep(0.05)
    # B downloads while A's agent holds the host; A's cleanup then removes every release
    # but its own and the one before it, which an early unpack of B's would be.
    ship_b = _start(ship.ship_script(url, CLIENT, second, "inv-b2"), bin_dir, "0")
    a_err = ship_a.communicate(timeout=30)[1]
    b_err = ship_b.communicate(timeout=30)[1]
    assert ship_a.returncode == 0, a_err
    assert ship_b.returncode == 0, b_err
    assert (releases / "current").resolve() == (releases / second).resolve()
    assert (releases / "previous").resolve() == (releases / first).resolve()
    assert (tmp_path / "ship-invocation").read_text() == "inv-b2\n"
    assert list((tmp_path / "incoming").iterdir()) == []
