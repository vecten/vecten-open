"""How vecten signs its Google Cloud requests, in one place.

With no argument, Google's application default credentials decide who signs: the runtime
account a host's token service names, a laptop's `gcloud auth application-default login`, or the
credentials file a GitHub Actions job points `GOOGLE_APPLICATION_CREDENTIALS` at. Given a
credential configuration, its JSON decides instead. Tests replace `credentials` and `session`
to keep every request in process.
"""

from __future__ import annotations

import json
import re
import tempfile
import warnings
from collections.abc import Generator
from contextlib import contextmanager
from functools import cache
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

from vecten_shared.output import ExitCode, Failure

if TYPE_CHECKING:
    from vecten_shared.provider import Provider

SCOPES = ("https://www.googleapis.com/auth/cloud-platform",)
# The name's prefix puts each configuration in its component's scope, so a host reads its own.
WAREHOUSE_SECRETS: dict[Literal["platform", "mcp"], str] = {
    "platform": "GOOGLE_CREDENTIALS_JSON",
    "mcp": "MCP_GOOGLE_CREDENTIALS_JSON",
}
_PLAIN_STATUS = re.compile(r"[A-Z_]{1,64}")


@cache
def _default_credentials() -> Any:
    import google.auth
    from google.auth.exceptions import GoogleAuthError

    try:
        found, _ = google.auth.default(scopes=SCOPES)
    except GoogleAuthError as exc:
        raise Failure(
            ExitCode.PREREQUISITE,
            f"no Google Cloud credentials ({type(exc).__name__}); on a laptop run "
            "`gcloud auth application-default login`",
        ) from None
    return found


# Loading a federated configuration signs in to find its project, so it is loaded once.
@cache
def _configured_credentials(info: str) -> Any:
    import google.auth
    from google.auth.exceptions import GoogleAuthError

    try:
        with warnings.catch_warnings():
            # The loader warns against configurations from strangers; this one is the operator's.
            warnings.simplefilter("ignore", DeprecationWarning)
            found, _ = google.auth.load_credentials_from_dict(json.loads(info), scopes=SCOPES)
    except (GoogleAuthError, ValueError, KeyError, TypeError) as exc:
        # The configuration can hold a private key, so nothing of it is quoted.
        raise Failure(
            ExitCode.CONFIG,
            f"the Google credential configuration cannot be used: {type(exc).__name__}",
        ) from None
    return found


def credentials(info: str | None = None) -> Any:
    """Credentials from the configuration `info`, else the application default ones."""
    return _default_credentials() if info is None else _configured_credentials(info)


def _warehouse_configuration(
    provider: Provider, component: Literal["platform", "mcp"]
) -> str | None:
    from vecten_shared.provider import SecretNotSet

    # A Google Cloud host may read its secrets but not list them, so absence shows only in the
    # read. Any other failure stands: the host's own identity must not replace a credential
    # that is stored but unreadable.
    try:
        return provider.get_secret(WAREHOUSE_SECRETS[component])
    except SecretNotSet:
        return None


def warehouse_credentials(provider: Provider, component: Literal["platform", "mcp"]) -> Any:
    """What `component` reaches BigQuery with: the configuration stored for it, else the
    host's own Google identity."""
    return credentials(_warehouse_configuration(provider, component))


@contextmanager
def warehouse_credentials_file(
    provider: Provider, component: Literal["platform", "mcp"]
) -> Generator[Path | None]:
    """The stored configuration as a file only this user reads, for a child process's
    `GOOGLE_APPLICATION_CREDENTIALS`, removed on exit; None where none is stored."""
    info = _warehouse_configuration(provider, component)
    if info is None:
        yield None
        return
    # NamedTemporaryFile creates its file with mode 0600.
    with tempfile.NamedTemporaryFile(
        "w", encoding="utf-8", prefix="vecten-google-", suffix=".json"
    ) as file:
        file.write(info)
        file.flush()
        yield Path(file.name)


def session(
    info: str | None = None, *, token: str | None = None, quota_project: str | None = None
) -> Any:
    """A `requests` session that signs each request with `credentials(info)`, or with the access
    token `token`, which it cannot renew.

    `quota_project` is the project a person's calls count against. Most APIs refuse a person's
    login without one, and the login file can name another project; a service account has its
    own and may lack the right to use any other.
    """
    from google.auth.transport.requests import AuthorizedSession

    if token is not None:
        from google.oauth2.credentials import Credentials

        return AuthorizedSession(Credentials(token=token))
    found = credentials(info)
    if quota_project is not None and is_person(found):
        found = found.with_quota_project(quota_project)
    return AuthorizedSession(found)


def is_person(found: Any) -> bool:
    """Whether the credentials are a person's own login."""
    from google.oauth2.credentials import Credentials

    return isinstance(found, Credentials)


def google_reason(status: int, body: object) -> str:
    """The HTTP status and Google's error status, as in `HTTP 403 PERMISSION_DENIED`.

    A Google error message can quote the request, so it is never kept; the status is a fixed
    identifier, kept only when it looks like one.
    """
    error = body.get("error") if isinstance(body, dict) else None
    named = error.get("status") if isinstance(error, dict) else None
    if isinstance(named, str) and _PLAIN_STATUS.fullmatch(named):
        return f"HTTP {status} {named}"
    return f"HTTP {status}"
