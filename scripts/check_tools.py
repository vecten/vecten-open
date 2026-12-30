#!/usr/bin/env python3
"""Report the tools a contributor needs: uv and Git for every check, the rest per test tier."""

from __future__ import annotations

import re
import shutil
import subprocess
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

PROBE_TIMEOUT_SECONDS = 30
# The first uv that parses pyproject.toml's `exclude-newer = "14 days"` and
# `exclude-newer-package = { playwright = false }`, and the uv.lock they produce.
MIN_UV_VERSION = (0, 9, 25)
# The test suite isolates Git from the developer's config with GIT_CONFIG_GLOBAL, which
# arrived in Git 2.32.
MIN_GIT_VERSION = (2, 32)
TERRAFORM_PIN_FILE = Path(".terraform-version")


@dataclass(frozen=True, slots=True)
class ToolSpec:
    name: str
    required: bool
    needed_for: str
    fix: str


TOOLS = (
    ToolSpec(
        "uv",
        True,
        "every target",
        "install uv 0.9.25 or later, https://docs.astral.sh/uv/getting-started/installation/",
    ),
    ToolSpec("git", True, "every target", "install Git 2.32 or later"),
    ToolSpec("docker", False, "make e2e, make images", "install Docker Desktop or Colima"),
    ToolSpec("terraform", False, "make terraform", "tenv tf install (reads .terraform-version)"),
)


@dataclass(frozen=True, slots=True)
class ToolCheck:
    name: str
    required: bool
    version: str | None
    problem: str | None
    needed_for: str
    fix: str


def parse_version(output: str | None) -> str | None:
    match = re.search(r"\d+\.\d+(?:\.\d+)?", output or "")
    return match[0] if match else None


def evaluate(
    found: Mapping[str, str | None], *, docker_running: bool, terraform_pin: str
) -> list[ToolCheck]:
    """Judge each tool from its `--version` output (None: not on PATH)."""
    checks = []
    for spec in TOOLS:
        version = parse_version(found.get(spec.name))
        checks.append(
            ToolCheck(
                name=spec.name,
                required=spec.required,
                version=version,
                problem=_problem(spec.name, version, docker_running, terraform_pin),
                needed_for=spec.needed_for,
                fix=spec.fix,
            )
        )
    return checks


def _release(version: str) -> tuple[int, ...]:
    return tuple(int(part) for part in version.split("."))


def _problem(name: str, version: str | None, docker_running: bool, pin: str) -> str | None:
    if version is None:
        return "not found"
    if name == "uv" and _release(version) < MIN_UV_VERSION:
        return "older than 0.9.25"
    if name == "git" and _release(version) < MIN_GIT_VERSION:
        return "older than 2.32"
    if name == "docker" and not docker_running:
        return "daemon not running"
    if name == "terraform" and version != pin:
        return f".terraform-version pins {pin}"
    return None


def exit_code(checks: Sequence[ToolCheck]) -> int:
    return 1 if any(c.required and c.problem for c in checks) else 0


def render(checks: Sequence[ToolCheck]) -> str:
    width = max(len(c.name) for c in checks)
    lines = ["Tools"]
    for check in checks:
        mark = "✓" if not check.problem else ("✗" if check.required else "!")
        line = f"  {mark} {check.name:<{width}}  {check.version or '-':<8}"
        if check.problem:
            line += f"  {check.problem}: {check.fix} ({check.needed_for})"
        lines.append(line)
    required = [c.name for c in checks if c.required and c.problem]
    optional = [c.name for c in checks if not c.required and c.problem]
    lines.append("")
    if required:
        lines.append(f"Not ready: fix {', '.join(required)}, then rerun make setup.")
    elif optional:
        lines.append(f"Ready for make preflight. Optional, for other tiers: {', '.join(optional)}.")
    else:
        lines.append("Ready for make preflight and every test tier.")
    return "\n".join(lines)


def probe(tool: str, *args: str) -> subprocess.CompletedProcess[str] | None:
    if shutil.which(tool) is None:
        return None
    try:
        return subprocess.run(
            [tool, *args], capture_output=True, text=True, timeout=PROBE_TIMEOUT_SECONDS
        )
    except subprocess.TimeoutExpired:
        return None


def main() -> int:
    found = {}
    for spec in TOOLS:
        result = probe(spec.name, "--version")
        found[spec.name] = result.stdout if result and result.returncode == 0 else None
    docker_info = probe("docker", "info")
    pin = TERRAFORM_PIN_FILE.read_text().strip() if TERRAFORM_PIN_FILE.is_file() else ""
    checks = evaluate(
        found,
        docker_running=docker_info is not None and docker_info.returncode == 0,
        terraform_pin=pin,
    )
    print(render(checks))
    return exit_code(checks)


if __name__ == "__main__":
    sys.exit(main())
