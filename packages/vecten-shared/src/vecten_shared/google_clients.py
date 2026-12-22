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
import warnings
from functools import cache
from typing import Any

from vecten_shared.output import ExitCode, Failure

SCOPES = ("https://www.googleapis.com/auth/cloud-platform",)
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


def session(info: str | None = None) -> Any:
    """A `requests` session that signs each request with `credentials(info)`."""
    from google.auth.transport.requests import AuthorizedSession

    return AuthorizedSession(credentials(info))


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
