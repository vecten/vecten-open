import importlib.util
import sys
from pathlib import Path

import pytest

from vecten.deploy.azure.arm import Arm, ArmError
from vecten_shared.output import ExitCode


def _fake_module():
    # Every package's test directory is a package named `tests`, so a relative import
    # resolves against whichever one pytest imported first; load the helper by path.
    name = "vecten_tests_azure_arm_fake"
    if name not in sys.modules:
        spec = importlib.util.spec_from_file_location(
            name, Path(__file__).with_name("azure_arm_fake.py")
        )
        assert spec is not None and spec.loader is not None
        module = importlib.util.module_from_spec(spec)
        sys.modules[name] = module
        spec.loader.exec_module(module)
    return sys.modules[name]


fake_module = _fake_module()
GROUP = "/subscriptions/sub/resourceGroups/vecten-acme-prod"


@pytest.fixture
def arm(monkeypatch):
    return fake_module.FakeArm().install(monkeypatch)


def client() -> Arm:
    return Arm(sleep=lambda seconds: None)


def test_get_reads_none_for_a_missing_resource(arm):
    assert client().get(GROUP, "2024-03-01") is None
    arm.add(GROUP, {"location": "polandcentral"})
    found = client().get(GROUP, "2024-03-01")
    assert found is not None
    assert found["location"] == "polandcentral"


def test_requests_carry_an_arm_token(arm):
    client().get(GROUP, "2024-03-01")
    assert arm.credential.scopes == ["https://management.azure.com/.default"]


def test_put_waits_for_a_long_operation(arm):
    path = f"{GROUP}/providers/Microsoft.Storage/storageAccounts/vtsexample"
    arm.slow[path.lower()] = 3
    done = client().put(path, "2023-05-01", {"location": "polandcentral"})
    assert done["properties"]["provisioningState"] == "Succeeded"
    polls = [p for m, p, _ in arm.calls if p.startswith("/operations/")]
    assert len(polls) == 4


def test_list_follows_next_link(arm):
    for n in range(5):
        arm.add(f"{GROUP}/providers/Microsoft.Network/dnszones/zone{n}.example")
    found = client().list(f"{GROUP}/providers/Microsoft.Network/dnszones", "2018-05-01")
    assert [z["name"] for z in found] == [f"zone{n}.example" for n in range(5)]


def test_an_error_names_the_method_type_status_and_code_only(arm):
    path = f"{GROUP}/providers/Microsoft.KeyVault/vaults/kvexample-platform"
    arm.fail[("PUT", path.lower())] = (403, "AuthorizationFailed")
    with pytest.raises(ArmError) as exc:
        client().put(path, "2023-07-01", {"properties": {"secret": "s3cr3t"}})
    assert exc.value.code == ExitCode.TOOL_FAILED
    assert exc.value.status == 403 and exc.value.error == "AuthorizationFailed"
    assert exc.value.message == (
        "Azure PUT Microsoft.KeyVault/vaults failed: HTTP 403 AuthorizationFailed"
    )
    assert "s3cr3t" not in exc.value.message and "fake" not in exc.value.message


def test_a_long_operation_that_fails_is_an_error(arm, monkeypatch):
    path = f"{GROUP}/providers/Microsoft.Storage/storageAccounts/vtsexample"
    arm.slow[path.lower()] = 1
    original = arm._operation

    def failing(request, key):
        response = original(request, key)
        if b"Succeeded" in response._content:
            failed = {"status": "Failed", "error": {"code": "Conflict"}}
            return fake_module._response(request, 200, failed)
        return response

    monkeypatch.setattr(arm, "_operation", failing)
    with pytest.raises(ArmError) as exc:
        client().put(path, "2023-05-01", {})
    assert exc.value.error == "Conflict"
    assert "Microsoft.Storage/storageAccounts" in exc.value.message


def test_a_created_resource_that_is_already_finished_is_not_polled(arm):
    path = f"{GROUP}/providers/Microsoft.ManagedIdentity/userAssignedIdentities/deploy"
    done = client().put(path, "2023-01-31", {"location": "polandcentral"})
    assert done["properties"]["provisioningState"] == "Succeeded"
    assert [m for m, p, _ in arm.calls] == ["PUT"]


def test_an_accepted_request_is_polled_at_its_location(arm, monkeypatch):
    path = f"{GROUP}/providers/Microsoft.Storage/storageAccounts/vtsexample"
    original = arm._put
    polls = []

    def accepted(request, path_, key, body):
        original(request, path_, key, body)
        return fake_module._response(
            request, 202, None, {"Location": "/operations/loc", "Retry-After": "0"}
        )

    def location(request, key):
        polls.append(key)
        return fake_module._response(request, 202 if len(polls) < 2 else 200, {})

    monkeypatch.setattr(arm, "_put", accepted)
    monkeypatch.setattr(arm, "_operation", location)
    done = client().put(path, "2023-05-01", {"location": "polandcentral"})
    assert done["properties"]["provisioningState"] == "Succeeded"
    assert polls == ["/operations/loc", "/operations/loc"]


def test_an_accepted_delete_is_waited_for(arm, monkeypatch):
    path = f"{GROUP}/providers/Microsoft.Compute/virtualMachines/vm/runCommands/x"
    arm.add(path)
    polls = []

    def accepted(request, **kwargs):
        if request.method == "DELETE":
            arm.calls.append(("DELETE", path, None))
            arm.resources.pop(path.lower(), None)
            return fake_module._response(
                request, 202, None, {"Location": "/operations/del", "Retry-After": "0"}
            )
        if "/operations/" in request.url:
            polls.append(request.url)
            return fake_module._response(request, 202 if len(polls) < 2 else 200, {})
        return original(request, **kwargs)

    original = arm.send
    monkeypatch.setattr(arm, "send", accepted)
    client().delete(path, "2024-07-01")
    assert len(polls) == 2
