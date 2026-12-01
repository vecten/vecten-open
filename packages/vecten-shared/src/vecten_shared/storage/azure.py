"""Objects in an Azure Blob Storage container, signed with the caller's Azure identity.

The accounts Vecten creates disable shared-key access, so every request carries an Entra ID
token, and the host's role assignments decide which blob paths it may touch.
"""

from __future__ import annotations

import builtins
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from vecten_shared import azure_clients
from vecten_shared.storage import split_prefix

URL_FORM = "az://<account>/<container>[/<prefix>]"


def _error_code(exc: Exception) -> object:
    # The storage SDK sets `error_code` on the exception it raises; azure-core does not declare it.
    return getattr(exc, "error_code", None)


@dataclass(frozen=True)
class AzureBlobStore:
    account: str
    container: str
    prefix: str

    def _blob(self, key: str):
        from azure.storage.blob import BlobServiceClient

        service = BlobServiceClient(
            f"https://{self.account}.blob.core.windows.net",
            credential=azure_clients.credential(),
            **azure_clients.client_options(),
        )
        return service.get_blob_client(self.container, self.prefix + key)

    def blob_url(self, key: str) -> str:
        """The blob's URL, which a holder of a role on its path reaches with its own token."""
        from urllib.parse import quote

        base = f"https://{self.account}.blob.core.windows.net/{self.container}/"
        return base + quote(self.prefix + key)

    def list(self, prefix: str) -> builtins.list[str]:
        """The keys under `prefix`, relative to the store's own prefix."""
        from azure.storage.blob import BlobServiceClient

        service = BlobServiceClient(
            f"https://{self.account}.blob.core.windows.net",
            credential=azure_clients.credential(),
            **azure_clients.client_options(),
        )
        names = service.get_container_client(self.container).list_blob_names(
            name_starts_with=self.prefix + prefix
        )
        return [name[len(self.prefix) :] for name in names]

    def get(self, key: str) -> bytes | None:
        from azure.core.exceptions import ResourceNotFoundError

        try:
            return self._blob(key).download_blob().readall()
        except ResourceNotFoundError as exc:
            # A missing container is a misplaced store, not a missing object.
            if _error_code(exc) == "BlobNotFound":
                return None
            raise

    def put(self, key: str, data: bytes) -> None:
        self._blob(key).upload_blob(data, overwrite=True)

    def put_file(self, key: str, path: Path) -> None:
        with path.open("rb") as stream:
            self._blob(key).upload_blob(stream, overwrite=True)

    def delete(self, key: str) -> None:
        """Delete the blob; a blob already gone is not an error."""
        from azure.core.exceptions import ResourceNotFoundError

        try:
            self._blob(key).delete_blob()
        except ResourceNotFoundError as exc:
            if _error_code(exc) != "BlobNotFound":
                raise

    def size(self, key: str) -> int | None:
        """The blob's size in bytes; None when it does not exist."""
        from azure.core.exceptions import ResourceNotFoundError

        try:
            return self._blob(key).get_blob_properties().size
        except ResourceNotFoundError as exc:
            if _error_code(exc) != "BlobNotFound":
                raise
            return None

    def lease(self, key: str) -> tuple[bool, dict[str, str]] | None:
        """Whether the blob is leased, and its metadata; None when it does not exist."""
        from azure.core.exceptions import ResourceNotFoundError

        try:
            properties = self._blob(key).get_blob_properties()
        except ResourceNotFoundError as exc:
            if _error_code(exc) != "BlobNotFound":
                raise
            return None
        return properties.lease.state == "leased", dict(properties.metadata or {})

    def exclusive(self, key: str, seconds: int, metadata: dict[str, str]) -> BlobLock:
        return BlobLock(self, key, seconds, metadata)


@dataclass
class BlobLock:
    """An exclusive lease on one blob, renewed from a thread while held, so a holder that dies
    frees it within `seconds`. The blob carries `metadata`, which names the holder to others."""

    store: AzureBlobStore
    key: str
    seconds: int
    metadata: dict[str, str]
    _lease: Any = field(default=None, init=False)
    _stop: threading.Event = field(default_factory=threading.Event, init=False)
    _lost: bool = field(default=False, init=False)
    _thread: threading.Thread | None = field(default=None, init=False)

    def acquire(self) -> bool:
        """True once held; False while another holder has it."""
        from azure.core.exceptions import HttpResponseError, ResourceExistsError

        blob = self.store._blob(self.key)
        try:
            blob.upload_blob(b"", overwrite=False)
        except ResourceExistsError:
            pass
        except HttpResponseError as exc:
            # Azure answers a create over a leased blob with LeaseIdMissing, not as existing.
            if _error_code(exc) != "LeaseIdMissing":
                raise
        try:
            self._lease = blob.acquire_lease(lease_duration=self.seconds)
        except HttpResponseError as exc:
            if exc.status_code == 409:
                return False
            raise
        blob.set_blob_metadata(self.metadata, lease=self._lease)
        self._thread = threading.Thread(target=self._renew, daemon=True)
        self._thread.start()
        return True

    def _renew(self) -> None:
        from azure.core.exceptions import AzureError

        while not self._stop.wait(self.seconds / 3):
            try:
                self._lease.renew()
            except AzureError:
                self._lost = True
                return

    def check(self) -> bool:
        """Renew the lease now; False when it lapsed, so another holder may have taken it."""
        from azure.core.exceptions import AzureError

        if not self._lost:
            try:
                self._lease.renew()
            except AzureError:
                self._lost = True
        return not self._lost

    def holder(self) -> dict[str, str]:
        """The metadata the current holder set; empty when the blob has none."""
        found = self.store.lease(self.key)
        return found[1] if found else {}

    def release(self) -> bool:
        """Release the lease; False when it lapsed while held, so another holder may have
        taken it meanwhile. A release Azure refuses leaves a lease that expires on its own."""
        from azure.core.exceptions import AzureError

        self._stop.set()
        if self._thread is not None:
            self._thread.join()
        try:
            self._lease.release()
        except AzureError:
            self._lost = True
        return not self._lost


def open_blob_store(url: str) -> AzureBlobStore:
    account, _, rest = url[len("az://") :].partition("/")
    container, _, path = rest.partition("/")
    if not account or not container:
        raise ValueError(f"unsupported bucket URL {url!r}; expected {URL_FORM}")
    return AzureBlobStore(account, container, split_prefix(path))
