"""Objects in an S3 bucket: AWS, or Scaleway Object Storage through the endpoint and keys the
VM agent puts in the environment."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

_MISSING = ("NoSuchKey", "404")


@dataclass(frozen=True)
class S3Store:
    bucket: str
    prefix: str

    def _client(self):
        import boto3

        return boto3.client("s3")

    def get(self, key: str) -> bytes | None:
        from botocore.exceptions import ClientError

        try:
            response = self._client().get_object(Bucket=self.bucket, Key=self.prefix + key)
        except ClientError as exc:
            if exc.response.get("Error", {}).get("Code") in _MISSING:
                return None
            raise
        with response["Body"] as body:
            return body.read()

    def put(self, key: str, data: bytes) -> None:
        self._client().put_object(Bucket=self.bucket, Key=self.prefix + key, Body=data)

    def put_file(self, key: str, path: Path) -> None:
        self._client().upload_file(str(path), self.bucket, self.prefix + key)
