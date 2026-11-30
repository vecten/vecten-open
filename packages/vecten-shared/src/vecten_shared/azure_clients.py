"""How vecten signs and sends its Azure SDK requests, in one place.

In a GitHub Actions job that may request an OIDC token, a `ClientAssertionCredential` asks
GitHub for a fresh token each time Azure needs one, as Terraform's `ARM_USE_OIDC` does: the
sign-in `azure/login` hands the Azure CLI cannot mint a token for a new resource once its
assertion has aged, an hour or more into a job (spike S8). Elsewhere `DefaultAzureCredential`
takes a VM's user-assigned identity from `AZURE_CLIENT_ID`, and a laptop's `az` login. Tests
set `TRANSPORT` and replace `credential` to keep every request in process.
"""

from __future__ import annotations

import json
import os
import re
from functools import cache
from typing import Any
from urllib.parse import quote
from urllib.request import Request, urlopen

from vecten_shared.output import ExitCode, Failure

TRANSPORT: Any = None
_PLAIN_CODE = re.compile(r"[A-Za-z0-9._-]{1,64}")


GITHUB_AUDIENCE = "api://AzureADTokenExchange"
_GITHUB_VARS = ("ACTIONS_ID_TOKEN_REQUEST_URL", "ACTIONS_ID_TOKEN_REQUEST_TOKEN")
_IDENTITY_VARS = ("AZURE_CLIENT_ID", "AZURE_TENANT_ID")


def github_assertion() -> str:
    """A fresh GitHub OIDC token for Azure's federated credentials."""
    url = os.environ["ACTIONS_ID_TOKEN_REQUEST_URL"]
    request = Request(
        f"{url}&audience={quote(GITHUB_AUDIENCE, safe='')}",
        headers={"Authorization": f"Bearer {os.environ['ACTIONS_ID_TOKEN_REQUEST_TOKEN']}"},
    )
    try:
        with urlopen(request, timeout=30) as response:
            doc = json.load(response)
    except (OSError, ValueError) as exc:
        raise Failure(
            ExitCode.TOOL_FAILED, f"GitHub's OIDC token request failed: {type(exc).__name__}"
        ) from None
    token = doc.get("value") if isinstance(doc, dict) else None
    if not isinstance(token, str) or not token:
        raise Failure(ExitCode.TOOL_FAILED, "GitHub's OIDC token request returned no token")
    return token


def github_federation() -> bool:
    """Whether this is a GitHub Actions job that signs in to Azure with its OIDC token."""
    return all(os.environ.get(name) for name in (*_GITHUB_VARS, *_IDENTITY_VARS))


def github_federation_missing() -> list[str]:
    """The variables a job that names an Azure client and may request an OIDC token lacks
    to sign in with it; without them it would fall back to a login that ages (spike S8)."""
    if not (os.environ.get(_GITHUB_VARS[0]) and os.environ.get("AZURE_CLIENT_ID")):
        return []
    return [n for n in (*_GITHUB_VARS, *_IDENTITY_VARS) if not os.environ.get(n)]


@cache
def _default_credential() -> Any:
    if github_federation():
        from azure.identity import ClientAssertionCredential

        return ClientAssertionCredential(
            os.environ["AZURE_TENANT_ID"], os.environ["AZURE_CLIENT_ID"], github_assertion
        )
    from azure.identity import DefaultAzureCredential

    return DefaultAzureCredential()


def credential() -> Any:
    return _default_credential()


def client_options() -> dict[str, Any]:
    return {"transport": TRANSPORT} if TRANSPORT is not None else {}


def azure_reason(exc: Exception) -> str:
    """The exception type and Azure's error code, as in `HttpResponseError Forbidden`.

    An Azure error message can quote the request, a secret value among them, so it is never
    kept; the code is a fixed identifier, kept only when it looks like one.
    """
    code = getattr(exc, "error_code", None) or getattr(getattr(exc, "error", None), "code", None)
    if isinstance(code, str) and _PLAIN_CODE.fullmatch(code):
        return f"{type(exc).__name__} {code}"
    return type(exc).__name__
