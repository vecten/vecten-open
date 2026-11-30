"""Where the dbt DAG keeps what outlives a run: each run's results, the commit last built,
when the last build finished and the relations the last full build made."""

from __future__ import annotations

import re
import shutil
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from vecten_shared.records import write_text_atomic
from vecten_shared.storage import ObjectStore, open_store, split_prefix
from vecten_shared.storage.s3 import S3Store

BUILT_COMMIT_KEY = "dbt/built_commit"
BUILD_FINISHED_KEY = "dbt/build_finished_at"
BUILT_RELATIONS_KEY = "dbt/built_relations.json"
ARTIFACT_DIR_VAR = "VECTEN_ARTIFACT_DIR"
ARTIFACT_URL_VAR = "VECTEN_ARTIFACT_URL"
DEFAULT_ARTIFACT_DIR = "/opt/airflow/artifacts"
_UNSAFE = re.compile(r"[^A-Za-z0-9_.-]")
_BUILT = ("model", "seed", "snapshot")
# What each materialization leaves in the warehouse; a custom one is named as it is.
_KINDS = {"incremental": "table", "seed": "table", "snapshot": "table"}


class ArtifactSink(Protocol):
    def put_text(self, key: str, text: str) -> None: ...

    def put_file(self, key: str, path: Path) -> None: ...

    def get_text(self, key: str) -> str | None: ...


@dataclass(frozen=True)
class DirectorySink:
    root: Path

    def put_text(self, key: str, text: str) -> None:
        path = self.root / key
        path.parent.mkdir(parents=True, exist_ok=True)
        write_text_atomic(path, text)

    def put_file(self, key: str, path: Path) -> None:
        dest = self.root / key
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(path, dest)

    def get_text(self, key: str) -> str | None:
        path = self.root / key
        return path.read_text(encoding="utf-8") if path.is_file() else None


@dataclass(frozen=True)
class StoreSink:
    """Keys in the environment's bucket, through the object store its URL names."""

    store: ObjectStore

    def put_text(self, key: str, text: str) -> None:
        self.store.put(key, text.encode("utf-8"))

    def put_file(self, key: str, path: Path) -> None:
        self.store.put(key, path.read_bytes())

    def get_text(self, key: str) -> str | None:
        data = self.store.get(key)
        return None if data is None else data.decode("utf-8")


@dataclass(frozen=True)
class S3Sink:
    """Keys under `prefix` in the environment's S3 bucket; the instance role grants the access."""

    bucket: str
    prefix: str

    def _sink(self) -> StoreSink:
        return StoreSink(S3Store(self.bucket, self.prefix))

    def put_text(self, key: str, text: str) -> None:
        self._sink().put_text(key, text)

    def put_file(self, key: str, path: Path) -> None:
        self._sink().put_file(key, path)

    def get_text(self, key: str) -> str | None:
        return self._sink().get_text(key)


def artifact_root(environ: Mapping[str, str]) -> Path:
    return Path(environ.get(ARTIFACT_DIR_VAR) or DEFAULT_ARTIFACT_DIR)


def sink_from_environ(environ: Mapping[str, str]) -> ArtifactSink:
    url = environ.get(ARTIFACT_URL_VAR) or ""
    if not url:
        return DirectorySink(artifact_root(environ))
    if url.startswith("s3://"):
        bucket, _, path = url[len("s3://") :].partition("/")
        return S3Sink(bucket, split_prefix(path))
    return StoreSink(open_store(url))


def _run_segment(run_id: str) -> str:
    safe = _UNSAFE.sub("_", run_id)
    # The segment is a directory name under dbt/runs, so `.` or `..` would leave that directory.
    if not safe.strip("."):
        safe = "_" * max(len(safe), 1)
    return safe


def run_keys(run_id: str) -> dict[str, str]:
    run = f"dbt/runs/{_run_segment(run_id)}"
    return {
        "build": f"{run}/build/run_results.json",
        "convention": f"{run}/convention/run_results.json",
        "sources": f"{run}/freshness/sources.json",
    }


def built_relations(manifest: dict) -> list[dict[str, str]]:
    """The relations a build of the manifest's project makes: one per model, seed and
    snapshot, but none for an ephemeral model, which dbt inlines."""
    relations = []
    for node in manifest.get("nodes", {}).values():
        materialized = node.get("config", {}).get("materialized")
        if node.get("resource_type") not in _BUILT or materialized == "ephemeral":
            continue
        relations.append(
            {
                "database": node["database"],
                "schema": node["schema"],
                "name": node.get("alias") or node["name"],
                "kind": _KINDS.get(materialized, materialized),
            }
        )
    return sorted(relations, key=lambda r: (r["database"], r["schema"], r["name"]))
