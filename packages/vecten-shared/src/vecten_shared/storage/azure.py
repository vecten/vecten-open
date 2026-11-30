"""Objects in an Azure Blob Storage container, signed with the caller's Azure identity.

The accounts Vecten creates disable shared-key access, so every request carries an Entra ID
token, and the host's role assignments decide which blob paths it may touch.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from vecten_shared import azure_clients
from vecten_shared.storage import split_prefix

URL_FORM = "az://<account>/<container>[/<prefix>]"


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

    def get(self, key: str) -> bytes | None:
        from azure.core.exceptions import ResourceNotFoundError

        try:
            return self._blob(key).download_blob().readall()
        except ResourceNotFoundError as exc:
            # A missing container is a misplaced store, not a missing object.
            if exc.error_code == "BlobNotFound":
                return None
            raise

    def put(self, key: str, data: bytes) -> None:
        self._blob(key).upload_blob(data, overwrite=True)

    def put_file(self, key: str, path: Path) -> None:
        with path.open("rb") as stream:
            self._blob(key).upload_blob(stream, overwrite=True)


def open_blob_store(url: str) -> AzureBlobStore:
    account, _, rest = url[len("az://") :].partition("/")
    container, _, path = rest.partition("/")
    if not account or not container:
        raise ValueError(f"unsupported bucket URL {url!r}; expected {URL_FORM}")
    return AzureBlobStore(account, container, split_prefix(path))
