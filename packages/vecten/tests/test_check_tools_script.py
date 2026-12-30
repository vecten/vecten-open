import importlib.util
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).parents[3] / "scripts" / "check_tools.py"
ALL_GOOD = {
    "uv": "uv 0.12.19 (Homebrew 2026-09-24 aarch64-apple-darwin)",
    "git": "git version 2.55.0",
    "docker": "Docker version 28.1.1, build 4eba377",
    "terraform": "Terraform v1.16.0\non darwin_arm64",
}


@pytest.fixture(scope="module")
def check_tools():
    spec = importlib.util.spec_from_file_location("check_tools", SCRIPT)
    if spec is None or spec.loader is None:
        raise ImportError(f"cannot load {SCRIPT}")
    module = importlib.util.module_from_spec(spec)
    # dataclasses resolve their module through sys.modules while the class is created.
    sys.modules["check_tools"] = module
    spec.loader.exec_module(module)
    yield module
    del sys.modules["check_tools"]


def evaluate(check_tools, found=None, docker_running=True, pin="1.16.0"):
    versions = {**ALL_GOOD, **(found or {})}
    return check_tools.evaluate(versions, docker_running=docker_running, terraform_pin=pin)


def by_name(checks):
    return {c.name: c for c in checks}


def test_every_tool_in_place_passes_with_its_version(check_tools):
    checks = evaluate(check_tools)
    assert [(c.name, c.version, c.problem) for c in checks] == [
        ("uv", "0.12.19", None),
        ("git", "2.55.0", None),
        ("docker", "28.1.1", None),
        ("terraform", "1.16.0", None),
    ]
    assert check_tools.exit_code(checks) == 0


def test_a_git_without_git_config_global_fails_the_setup(check_tools):
    checks = evaluate(check_tools, {"git": "git version 2.31.8"})
    assert "2.32" in by_name(checks)["git"].problem
    assert check_tools.exit_code(checks) == 1


@pytest.mark.parametrize("version", ["0.8.15", "0.9.24"])
def test_a_uv_that_cannot_read_the_lock_fails_the_setup(check_tools, version):
    checks = evaluate(check_tools, {"uv": f"uv {version}"})
    assert by_name(checks)["uv"].problem == "older than 0.9.25"
    assert check_tools.exit_code(checks) == 1
    line = next(line for line in check_tools.render(checks).splitlines() if " uv " in line)
    assert line.startswith("  ✗ uv") and "install uv 0.9.25 or later" in line


@pytest.mark.parametrize("version", ["0.9.25", "0.10.0", "1.0.0"])
def test_a_uv_from_the_minimum_up_passes(check_tools, version):
    checks = evaluate(check_tools, {"uv": f"uv {version}"})
    assert by_name(checks)["uv"].problem is None


def test_a_missing_required_tool_fails_the_setup(check_tools):
    checks = evaluate(check_tools, {"uv": None})
    assert by_name(checks)["uv"].problem == "not found"
    assert check_tools.exit_code(checks) == 1


def test_optional_tools_warn_without_failing(check_tools):
    checks = evaluate(check_tools, {"terraform": "Terraform v1.16.4"}, docker_running=False)
    assert "pins 1.16.0" in by_name(checks)["terraform"].problem
    assert by_name(checks)["docker"].problem == "daemon not running"
    assert check_tools.exit_code(checks) == 0


def test_the_report_marks_each_tool_and_ends_with_what_to_do(check_tools):
    checks = evaluate(check_tools, {"terraform": None})
    lines = check_tools.render(checks).splitlines()
    assert lines[0] == "Tools"
    assert lines[1].startswith("  ✓ uv ") and lines[1].rstrip().endswith("0.12.19")
    terraform = next(line for line in lines if " terraform " in line)
    assert terraform.startswith("  ! terraform") and "not found" in terraform
    assert lines[-1] == "Ready for make preflight. Optional, for other tiers: terraform."


def test_the_report_names_the_required_tools_to_fix(check_tools):
    checks = evaluate(check_tools, {"git": None})
    lines = check_tools.render(checks).splitlines()
    assert next(line for line in lines if " git " in line).startswith("  ✗ git")
    assert lines[-1] == "Not ready: fix git, then rerun make setup."
