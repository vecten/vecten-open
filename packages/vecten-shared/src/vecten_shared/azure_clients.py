"""How runtime code signs and sends its Azure SDK requests, in one place.

`DefaultAzureCredential` takes a VM's user-assigned identity from `AZURE_CLIENT_ID`, and a
laptop's `az` login otherwise. Tests set `TRANSPORT` and replace `credential` to keep every
request in process.
"""

from __future__ import annotations

import re
from functools import cache
from typing import Any

TRANSPORT: Any = None
_PLAIN_CODE = re.compile(r"[A-Za-z0-9._-]{1,64}")


@cache
def _default_credential() -> Any:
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
