"""Objects in a Cloud Storage bucket, signed with the caller's Google identity."""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from vecten_shared import google_clients
from vecten_shared.storage import split_prefix

URL_FORM = "gs://<bucket>[/<prefix>]"
_BUCKET = re.compile(r"[a-z0-9][a-z0-9._-]{1,220}[a-z0-9]")
# Google answers 404 for a missing bucket too, and only the message tells the two apart.
_NO_OBJECT = "No such object: "


@dataclass(frozen=True)
class GcsStore:
    bucket: str
    prefix: str

    def _blob(self, key: str):
        from google.cloud.storage import Client

        client = Client(
            project=None,
            credentials=google_clients.credentials(),
            _http=google_clients.session(),
        )
        return client.bucket(self.bucket).blob(self.prefix + key)

    def get(self, key: str) -> bytes | None:
        from google.api_core.exceptions import NotFound

        try:
            return self._blob(key).download_as_bytes()
        except NotFound as exc:
            if _NO_OBJECT in str(exc):
                return None
            raise

    def put(self, key: str, data: bytes) -> None:
        self._blob(key).upload_from_string(data, content_type="application/octet-stream")

    def put_file(self, key: str, path: Path) -> None:
        self._blob(key).upload_from_filename(str(path))


def open_gcs_store(url: str) -> GcsStore:
    bucket, _, path = url[len("gs://") :].partition("/")
    if not _BUCKET.fullmatch(bucket):
        raise ValueError(f"unsupported bucket URL {url!r}; expected {URL_FORM}")
    return GcsStore(bucket, split_prefix(path))
