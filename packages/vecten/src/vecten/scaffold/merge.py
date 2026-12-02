"""Copier merges static snapshots in temporary repositories, never executing project hooks."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
from collections.abc import Generator, Mapping
from contextlib import contextmanager
from pathlib import Path

import yaml
from copier import run_update
from plumbum import local

from vecten_shared.output import ExitCode, Failure

MERGE_ANSWERS = ".vecten-merge-answers.yml"
# The snapshots and the merge must see exactly the files given, whatever the user's own Git
# setup says: a global ignore would drop a file and hide an owner's edit from the merge, a hook
# would rewrite files, and whitespace or signing settings would change or fail commits. The
# ignore and attributes files have defaults under XDG_CONFIG_HOME that no config file names, so
# they are pinned too.
ISOLATED_GIT_ENV = {
    "GIT_CONFIG_GLOBAL": os.devnull,
    "GIT_CONFIG_NOSYSTEM": "1",
    "GIT_ATTR_NOSYSTEM": "1",
    "GIT_CONFIG_COUNT": "3",
    "GIT_CONFIG_KEY_0": "core.excludesFile",
    "GIT_CONFIG_VALUE_0": os.devnull,
    "GIT_CONFIG_KEY_1": "core.attributesFile",
    "GIT_CONFIG_VALUE_1": os.devnull,
    "GIT_CONFIG_KEY_2": "core.hooksPath",
    "GIT_CONFIG_VALUE_2": os.devnull,
}
# Git first honors GIT_CONFIG_GLOBAL in 2.32.
MIN_GIT_VERSION = (2, 32)


def isolated_git_env(environ: Mapping[str, str]) -> dict[str, str]:
    """`environ` without any GIT_* variable of the caller's, plus the isolation above."""
    kept = {name: value for name, value in environ.items() if not name.startswith("GIT_")}
    return kept | ISOLATED_GIT_ENV


@contextmanager
def isolated_copier_git() -> Generator[None]:
    # Copier uses plumbum for Git, but its version discovery also starts subprocesses
    # directly. Both environments must describe the same temporary repository.
    inherited = {key: value for key, value in os.environ.items() if key.startswith("GIT_")}
    with local.env():
        for name in [name for name in local.env.keys() if name.startswith("GIT_")]:
            del local.env[name]
        local.env.update(ISOLATED_GIT_ENV)
        try:
            for name in inherited:
                del os.environ[name]
            os.environ.update(ISOLATED_GIT_ENV)
            yield
        finally:
            for name in ISOLATED_GIT_ENV:
                os.environ.pop(name, None)
            os.environ.update(inherited)


def require_git() -> None:
    need = ".".join(map(str, MIN_GIT_VERSION))
    message = f"Merging the template needs Git {need} or later"
    try:
        result = subprocess.run(
            ["git", "--version"], capture_output=True, text=True, timeout=30, check=True
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise Failure(ExitCode.PREREQUISITE, f"{message}: {exc}") from None
    found = result.stdout.strip()
    match = re.search(r"(\d+)\.(\d+)", found)
    version = (int(match[1]), int(match[2])) if match else (0, 0)
    if version < MIN_GIT_VERSION:
        raise Failure(ExitCode.PREREQUISITE, f"{message}, found {found!r}")


def git(root: Path, *args: str) -> None:
    result = subprocess.run(
        [
            "git",
            "-c",
            "user.name=Vecten update",
            "-c",
            "user.email=update@vecten.invalid",
            "-c",
            "commit.gpgsign=false",
            "-c",
            "core.hooksPath=/dev/null",
            *args,
        ],
        cwd=root,
        env=isolated_git_env(os.environ),
        capture_output=True,
        text=True,
    )
    if result.returncode:
        raise Failure(ExitCode.TOOL_FAILED, f"update: git {args[0]} failed: {result.stderr}")


def put(root: Path, files: dict[str, str]) -> None:
    for name, text in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")


def merge_snapshots(
    work: Path, old: dict[str, str], new: dict[str, str], current: dict[str, str]
) -> tuple[dict[str, str], list[str]]:
    require_git()
    source, staged = work / "source", work / "merged"
    source.mkdir()
    (source / "copier.yml").write_text(
        "_subdirectory: files\n_templates_suffix: .vecten-never-render\n"
    )
    put(source / "files", {**old, ".vecten-merge-keep": ""})
    git(source, "init")
    git(source, "add", "--all", "--force")
    git(source, "commit", "-m", "pristine old release")
    git(source, "tag", "v1")
    staged.mkdir()
    put(staged, current)
    (staged / MERGE_ANSWERS).write_text(yaml.safe_dump({"_src_path": str(source), "_commit": "v1"}))
    git(staged, "init")
    git(staged, "config", "core.hooksPath", "/dev/null")
    git(staged, "config", "commit.gpgsign", "false")
    git(staged, "add", "--all", "--force")
    git(staged, "commit", "-m", "project edits")
    shutil.rmtree(source / "files")
    put(source / "files", {**new, ".vecten-merge-keep": ""})
    git(source, "add", "--all", "--force")
    git(source, "commit", "--allow-empty", "-m", "new release")
    git(source, "tag", "v2")
    with isolated_copier_git():
        run_update(
            staged,
            vcs_ref="v2",
            answers_file=MERGE_ANSWERS,
            defaults=True,
            quiet=True,
            overwrite=True,
            skip_tasks=True,
        )
    merged = {
        name: (staged / name).read_text()
        for name in old.keys() | new.keys()
        if (staged / name).is_file()
    }
    conflicts = sorted(
        name
        for name, text in merged.items()
        if "<<<<<<< before updating" in text or (staged / (name + ".rej")).exists()
    )
    # Deleted files that changed upstream require a decision, even if Git retains one side.
    conflicts += [
        name for name in old if name not in current and name in new and old[name] != new[name]
    ]
    conflicts += [
        name for name in old if name not in new and name in current and old[name] != current[name]
    ]
    conflicts += [
        name for name in new if name not in old and name in current and new[name] != current[name]
    ]
    return merged, sorted(set(conflicts))
