"""The environment's bucket as an object store, chosen by the bucket URL's scheme.

A URL names the bucket and, optionally, a key prefix every key is placed under:
`s3://<bucket>[/<prefix>]` on AWS and Scaleway, `az://<account>/<container>[/<prefix>]` on
Azure, `gs://<bucket>[/<prefix>]` on Google Cloud. The cloud SDKs are imported only when a
store is used, so importing this module loads none of them.
"""

from __future__ import annotations

from pathlib import Path
from typing import Protocol

SCHEMES = ("s3://", "az://", "gs://")


class ObjectStore(Protocol):
    def get(self, key: str) -> bytes | None: ...

    def put(self, key: str, data: bytes) -> None: ...

    def put_file(self, key: str, path: Path) -> None: ...


def split_prefix(path: str) -> str:
    """The key prefix a URL's path names: empty, or ending in exactly one `/`."""
    path = path.strip("/")
    return f"{path}/" if path else ""


def open_store(url: str) -> ObjectStore:
    if url.startswith("s3://"):
        from vecten_shared.storage.s3 import S3Store

        bucket, _, path = url[len("s3://") :].partition("/")
        return S3Store(bucket, split_prefix(path))
    if url.startswith("az://"):
        from vecten_shared.storage.azure import open_blob_store

        return open_blob_store(url)
    if url.startswith("gs://"):
        from vecten_shared.storage.gcs import open_gcs_store

        return open_gcs_store(url)
    raise ValueError(f"unsupported bucket URL {url!r}; expected one of {', '.join(SCHEMES)}")
