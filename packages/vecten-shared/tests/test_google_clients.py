import json
import subprocess
import sys

import google.auth
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from google.auth.exceptions import DefaultCredentialsError

from vecten_shared import google_clients
from vecten_shared.output import ExitCode, Failure


def service_account_key() -> str:
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pem = key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    )
    return json.dumps(
        {
            "type": "service_account",
            "client_email": "loader@acme-data.iam.gserviceaccount.com",
            "private_key": pem.decode(),
            "token_uri": "https://oauth2.googleapis.com/token",
        }
    )


@pytest.fixture(autouse=True)
def fresh():
    google_clients._default_credentials.cache_clear()
    yield
    google_clients._default_credentials.cache_clear()


def test_the_default_credentials_are_looked_up_once(monkeypatch):
    asked = []

    def default(scopes):
        asked.append(scopes)
        return object(), "acme-prod"

    monkeypatch.setattr(google.auth, "default", default)
    assert google_clients.credentials() is google_clients.credentials()
    assert asked == [("https://www.googleapis.com/auth/cloud-platform",)]


def test_no_default_credentials_names_the_login(monkeypatch):
    def default(scopes):
        raise DefaultCredentialsError("looked in /home/jane/.config")

    monkeypatch.setattr(google.auth, "default", default)
    with pytest.raises(Failure) as exc:
        google_clients.credentials()
    assert exc.value.code == ExitCode.PREREQUISITE
    assert "gcloud auth application-default login" in exc.value.message
    assert "/home/jane" not in exc.value.message


def test_a_given_configuration_is_used_instead_of_the_default(monkeypatch):
    def default(scopes):
        raise AssertionError("the default credentials were asked for")

    monkeypatch.setattr(google.auth, "default", default)
    info = service_account_key()
    found = google_clients.credentials(info)
    assert found.service_account_email == "loader@acme-data.iam.gserviceaccount.com"
    assert google_clients.session(info).credentials is found


@pytest.mark.parametrize(
    "info",
    [
        "s3cr3t not json",
        '"s3cr3t"',
        '{"type": "s3cr3t"}',
        '{"type": "service_account", "private_key": "s3cr3t"}',
    ],
)
def test_an_unusable_configuration_is_refused_without_quoting_it(info):
    with pytest.raises(Failure) as exc:
        google_clients.credentials(info)
    assert exc.value.code == ExitCode.CONFIG
    assert "s3cr3t" not in exc.value.message


@pytest.mark.parametrize(
    ("body", "reason"),
    [
        ({"error": {"status": "PERMISSION_DENIED", "message": "s3cr3t"}}, "PERMISSION_DENIED"),
        ({"error": {"status": "not a status: s3cr3t"}}, None),
        ({"error": "s3cr3t"}, None),
        (None, None),
    ],
)
def test_a_google_reason_is_the_status_only(body, reason):
    expected = f"HTTP 403 {reason}" if reason else "HTTP 403"
    assert google_clients.google_reason(403, body) == expected


def test_importing_the_runtime_seams_loads_no_google_library():
    code = (
        "import sys, vecten_shared.provider, vecten_shared.provider.gcp, "
        "vecten_shared.storage, vecten_shared.storage.gcs, vecten_shared.google_clients; "
        "print(sorted(m for m in sys.modules if m == 'google' or m.startswith('google.')))"
    )
    proc = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout.strip() == "[]"
