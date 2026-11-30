"""Azure at run time: secrets from Key Vault, connections and logs from the outputs file.

Code on the VMs gets this class; it signs with the VM's managed identity (see
`vecten_shared.azure_clients`). Each secret scope has a vault of its own, named
`<secret_prefix>-<scope>` from the outputs, because Key Vault grants read per vault, not per
name prefix. A name `NAME` is stored as `NAME` with every `_` replaced by `-`, the only
punctuation Key Vault allows; since a vecten name holds no `-`, the mapping reverses. Key Vault
compares names without regard to case, so only upper-case names are accepted here.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from vecten_shared import azure_clients
from vecten_shared.names import check_secret_name
from vecten_shared.output import ExitCode, Failure
from vecten_shared.provider import SCOPES, LogTarget, scope_for
from vecten_shared.provider.runtime import RUNTIME_WRITABLE, OutputsRuntimeProvider

__all__ = [
    "RUNTIME_WRITABLE",
    "AzureRuntimeProvider",
    "azure_secret_name",
    "azure_vault_url",
    "vecten_secret_name",
]

MAX_NAME = 127
_UPPER_NAME = re.compile(r"[A-Z_][A-Z0-9_]*")
NAME_RULE = (
    "on Azure a secret name is upper-case letters, digits and underscores, not starting with "
    f"a digit, at most {MAX_NAME} characters, because Key Vault compares names without regard "
    "to case"
)


def azure_secret_name(name: str) -> str:
    check_secret_name(name)
    if not _UPPER_NAME.fullmatch(name) or len(name) > MAX_NAME:
        raise Failure(ExitCode.USAGE, f"{NAME_RULE}; got {name!r}")
    return name.replace("_", "-")


def vecten_secret_name(stored: str) -> str | None:
    """The vecten name a Key Vault secret holds, or None for a secret vecten would not write."""
    name = stored.replace("-", "_")
    if not _UPPER_NAME.fullmatch(name) or len(name) > MAX_NAME:
        return None
    return name


def azure_vault_url(prefix: str, scope: str) -> str:
    return f"https://{prefix}-{scope}.vault.azure.net"


# The content type of the stand-in Terraform creates for each secret a VM writes later.
PLACEHOLDER = "vecten/unset"


def _store_failure(operation: str, exc: Exception) -> Failure:
    reason = azure_clients.azure_reason(exc)
    return Failure(ExitCode.TOOL_FAILED, f"Key Vault {operation} failed: {reason}")


class AzureRuntimeProvider(OutputsRuntimeProvider):
    def __init__(self, project_root: Path, env: str):
        super().__init__(project_root, env)
        self._clients: dict[str, Any] = {}

    def _vault_prefix(self) -> str:
        return self.outputs().secret_prefix

    def _client(self, scope: str) -> Any:
        if scope not in self._clients:
            from azure.keyvault.secrets import SecretClient

            self._clients[scope] = SecretClient(
                azure_vault_url(self._vault_prefix(), scope),
                credential=azure_clients.credential(),
                **azure_clients.client_options(),
            )
        return self._clients[scope]

    def get_secret(self, name: str) -> str:
        stored = azure_secret_name(name)
        set_hint = f"run `vecten secret set {name} --env {self.env}`"
        from azure.core.exceptions import AzureError, ResourceNotFoundError

        try:
            found = self._client(scope_for(name)).get_secret(stored)
        except ResourceNotFoundError:
            found = None
        except AzureError as exc:
            raise _store_failure("GetSecret", exc) from None
        if found is None or found.properties.content_type == PLACEHOLDER:
            raise Failure(
                ExitCode.PREREQUISITE, f"secret {name} is not set in {self.env}; {set_hint}"
            )
        value = found.value
        if not value:
            raise Failure(
                ExitCode.PREREQUISITE, f"secret {name} in {self.env} holds no value; {set_hint}"
            )
        return value

    def put_secret(self, name: str, value: str) -> None:
        stored = azure_secret_name(name)
        if not self.may_write(name):
            raise self._write_refused(name)
        from azure.core.exceptions import AzureError

        try:
            self._client(scope_for(name)).set_secret(stored, value)
        except AzureError as exc:
            raise _store_failure("SetSecret", exc) from None

    # A VM's identity holds a role on its own scopes' vaults only, so a vault that refuses its
    # listing holds no name it could read; the operator's listing sets this off and reports it.
    skips_refused_vaults = True

    def list_secrets(self) -> list[str]:
        from azure.core.exceptions import AzureError, HttpResponseError

        names: set[str] = set()
        for scope in SCOPES:
            try:
                stored = [
                    entry.name
                    for entry in self._client(scope).list_properties_of_secrets()
                    if entry.content_type != PLACEHOLDER
                ]
            except HttpResponseError as exc:
                if exc.status_code == 403 and self.skips_refused_vaults:
                    continue
                raise _store_failure("GetSecrets", exc) from None
            except AzureError as exc:
                raise _store_failure("GetSecrets", exc) from None
            for entry in stored:
                name = vecten_secret_name(entry or "")
                # get_secret reads a name only from its own scope's vault, so the listing does too.
                if name and scope_for(name) == scope:
                    names.add(name)
        return sorted(names)

    def log_target(self, env: str) -> LogTarget:
        self._check_env(env)
        return LogTarget(kind="bucket", location=f"{self.outputs().bucket}/platform/logs")
