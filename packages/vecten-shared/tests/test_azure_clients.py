import io
import json

import pytest

from vecten_shared import azure_clients

CI = {
    "ACTIONS_ID_TOKEN_REQUEST_URL": "https://token.actions.example/request?x=1",
    "ACTIONS_ID_TOKEN_REQUEST_TOKEN": "runner-token",
    "AZURE_CLIENT_ID": "00000000-0000-0000-0000-0000000000c1",
    "AZURE_TENANT_ID": "00000000-0000-0000-0000-0000000000a1",
}


@pytest.fixture(autouse=True)
def fresh(monkeypatch):
    azure_clients._default_credential.cache_clear()
    for name in CI:
        monkeypatch.delenv(name, raising=False)
    yield
    azure_clients._default_credential.cache_clear()


def test_ci_signs_in_with_a_fresh_github_token_each_time(monkeypatch):
    from azure.identity import ClientAssertionCredential

    for name, value in CI.items():
        monkeypatch.setenv(name, value)
    requests = []

    def urlopen(request, timeout):
        requests.append((request.full_url, request.get_header("Authorization")))
        return io.BytesIO(json.dumps({"value": f"github-jwt-{len(requests)}"}).encode())

    monkeypatch.setattr(azure_clients, "urlopen", urlopen)
    assert isinstance(azure_clients.credential(), ClientAssertionCredential)
    assert azure_clients.github_assertion() == "github-jwt-1"
    assert azure_clients.github_assertion() == "github-jwt-2"
    assert (
        requests
        == [
            (
                "https://token.actions.example/request?x=1&audience=api%3A%2F%2FAzureADTokenExchange",
                "Bearer runner-token",
            )
        ]
        * 2
    )


def test_a_github_answer_without_a_token_is_a_tool_failure(monkeypatch):
    from vecten_shared.output import ExitCode, Failure

    for name, value in CI.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setattr(azure_clients, "urlopen", lambda request, timeout: io.BytesIO(b"{}"))
    with pytest.raises(Failure) as exc:
        azure_clients.github_assertion()
    assert exc.value.code == ExitCode.TOOL_FAILED and "GitHub" in exc.value.message


def test_a_laptop_uses_the_default_chain(monkeypatch):
    from azure.identity import DefaultAzureCredential

    assert isinstance(azure_clients.credential(), DefaultAzureCredential)


def test_a_vm_without_the_runner_variables_uses_the_default_chain(monkeypatch):
    from azure.identity import DefaultAzureCredential

    monkeypatch.setenv("AZURE_CLIENT_ID", CI["AZURE_CLIENT_ID"])
    assert isinstance(azure_clients.credential(), DefaultAzureCredential)
