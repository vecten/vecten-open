import os
import re
import subprocess
from pathlib import Path

import pytest
import yaml

REPO = Path(__file__).resolve().parents[3]
FORMS = REPO / ".github" / "ISSUE_TEMPLATE"


def test_community_files_exist():
    for name in ("CODE_OF_CONDUCT.md", "SECURITY.md", "CHANGELOG.md", "CONTRIBUTING.md"):
        assert (REPO / name).is_file(), name
    assert (REPO / ".github" / "pull_request_template.md").is_file()


def test_issue_forms_parse():
    for name in ("bug.yml", "feature.yml"):
        form = yaml.safe_load((FORMS / name).read_text())
        assert form["name"] and form["description"], name
        assert isinstance(form["body"], list) and form["body"], name
    config = yaml.safe_load((FORMS / "config.yml").read_text())
    assert config["blank_issues_enabled"] is False
    assert any("discussions" in link["url"] for link in config["contact_links"])


def test_code_of_conduct_names_a_contact():
    assert "@m-puchala" in (REPO / "CODE_OF_CONDUCT.md").read_text()


def test_changelog_has_the_first_release():
    assert "## [0.1.0]" in (REPO / "CHANGELOG.md").read_text()


def test_ci_declares_read_only_permissions():
    workflow = yaml.safe_load((REPO / ".github" / "workflows" / "ci.yml").read_text())
    assert workflow["permissions"] == {"contents": "read"}


def test_ci_type_checks_everything_with_no_baseline():
    workflow = yaml.safe_load((REPO / ".github" / "workflows" / "ci.yml").read_text())
    runs = [step.get("run", "") for step in workflow["jobs"]["lint"]["steps"]]
    assert "uv run ty check" in runs
    assert not any("baseline" in run for run in runs)
    assert not (REPO / ".ty-baseline.json").exists()


def _ci_jobs():
    return yaml.safe_load((REPO / ".github" / "workflows" / "ci.yml").read_text())["jobs"]


def _runs(job):
    return "\n".join(step.get("run", "") for step in job["steps"])


def _workflow(name):
    return yaml.safe_load((REPO / ".github" / "workflows" / name).read_text())


def test_ci_requires_the_secrets_scan_but_not_the_dependency_audit():
    jobs = _ci_jobs()
    assert "secrets" in jobs["required"]["needs"]
    assert "audit" not in jobs


def test_the_secrets_scan_runs_a_checksum_verified_gitleaks_over_the_change_only():
    job = _ci_jobs()["secrets"]
    (install,) = [s for s in job["steps"] if "GITLEAKS_SHA256" in s.get("env", {})]
    assert re.fullmatch(r"[0-9a-f]{64}", install["env"]["GITLEAKS_SHA256"])
    assert re.fullmatch(r"\d+\.\d+\.\d+", install["env"]["GITLEAKS_VERSION"])
    assert "sha256sum --check --strict" in install["run"]
    runs = _runs(job)
    assert '--log-opts="$base..$GITHUB_SHA"' in runs
    assert "--redact" in runs
    (checkout,) = [s for s in job["steps"] if "actions/checkout@" in s.get("uses", "")]
    assert checkout["with"] == {"fetch-depth": 0, "persist-credentials": False}


FAKE_GITLEAKS = """\
#!/bin/sh
printf '%s\\n' "$*" > "$FAKE_ARGS"
"""
GIT_ENV = {"GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_NOSYSTEM": "1"}


def _commit(repo, message):
    subprocess.run(
        [
            "git",
            "-c",
            "user.name=t",
            "-c",
            "user.email=t@example.invalid",
            "-c",
            "commit.gpgsign=false",
            "commit",
            "-q",
            "--allow-empty",
            "-m",
            message,
        ],
        cwd=repo,
        env={**os.environ, **GIT_ENV},
        check=True,
    )
    return subprocess.run(
        ["git", "rev-parse", "HEAD"],
        cwd=repo,
        env={**os.environ, **GIT_ENV},
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()


def _run_scan(tmp_path, base_sha):
    (step,) = [s for s in _ci_jobs()["secrets"]["steps"] if "BASE_SHA" in s.get("env", {})]
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-q"], cwd=repo, env={**os.environ, **GIT_ENV}, check=True)
    first = _commit(repo, "first")
    head = _commit(repo, "second")
    runner_temp = tmp_path / "runner"
    runner_temp.mkdir()
    gitleaks = runner_temp / "gitleaks"
    gitleaks.write_text(FAKE_GITLEAKS)
    gitleaks.chmod(0o755)
    script = tmp_path / "scan.sh"
    script.write_text(step["run"])
    args = tmp_path / "args"
    env = {
        **os.environ,
        **GIT_ENV,
        "BASE_SHA": base_sha(first),
        "GITHUB_SHA": head,
        "RUNNER_TEMP": str(runner_temp),
        "FAKE_ARGS": str(args),
    }
    result = subprocess.run(
        ["bash", "--noprofile", "--norc", "-e", str(script)],
        cwd=repo,
        env=env,
        capture_output=True,
        text=True,
    )
    return result, args, first, head


def test_the_secrets_scan_covers_the_range_from_its_base(tmp_path):
    result, args, first, head = _run_scan(tmp_path, lambda first: first)
    assert result.returncode == 0, result.stderr
    assert f"--log-opts={first}..{head}" in args.read_text()


@pytest.mark.parametrize("base", ["", "0" * 40])
def test_a_scan_with_no_base_covers_the_last_commit(tmp_path, base):
    result, args, _, head = _run_scan(tmp_path, lambda _: base)
    assert result.returncode == 0, result.stderr
    assert f"--log-opts=HEAD^1..{head}" in args.read_text()


def test_a_scan_whose_base_is_missing_fails_instead_of_scanning_nothing(tmp_path):
    missing = "1" * 40
    result, args, _, _ = _run_scan(tmp_path, lambda _: missing)
    assert result.returncode != 0
    assert "refused" in result.stderr and missing in result.stderr
    assert not args.exists()


FINGERPRINT = re.compile(r"[0-9a-f]{40}:[^:\s]+:[a-z0-9-]+:\d+")


def test_the_gitleaks_ignore_lists_only_fingerprints_of_past_commits():
    lines = (REPO / ".gitleaksignore").read_text().splitlines()
    entries = [line for line in lines if line and not line.startswith("#")]
    assert entries
    assert all(FINGERPRINT.fullmatch(entry) for entry in entries), entries
    assert entries == sorted(set(entries))


def test_the_dependency_audit_runs_on_dependency_changes_and_daily_with_a_pinned_uv():
    workflow = _workflow("audit.yml")
    assert workflow["permissions"] == {"contents": "read"}
    triggers = workflow[True]  # PyYAML reads `on` as True
    paths = ["uv.lock", "**/pyproject.toml", ".github/workflows/audit.yml"]
    assert triggers["pull_request"] == {"paths": paths}
    assert triggers["push"] == {"branches": ["main", "release/**"], "paths": paths}
    assert triggers["schedule"]
    (job,) = workflow["jobs"].values()
    (setup,) = [s for s in job["steps"] if "astral-sh/setup-uv@" in s.get("uses", "")]
    assert re.fullmatch(r"\d+\.\d+\.\d+", setup["with"]["version"])
    assert "uv audit --locked --preview-features audit-command" in _runs(job)


def test_codeql_analyses_python_javascript_and_the_workflows_with_pinned_actions():
    text = (REPO / ".github" / "workflows" / "codeql.yml").read_text()
    workflow = yaml.safe_load(text)
    assert workflow["permissions"] == {"contents": "read"}
    (job,) = workflow["jobs"].values()
    assert job["permissions"] == {"contents": "read", "security-events": "write"}
    assert job["strategy"]["matrix"]["language"] == ["python", "actions", "javascript-typescript"]
    uses = re.findall(r"uses: (\S+)", text)
    assert uses and all(re.fullmatch(r"[\w.-]+/[\w./-]+@[0-9a-f]{40}", u) for u in uses)
    assert {"pull_request", "push", "schedule"} <= set(workflow[True])


def test_codeql_cancels_only_a_superseded_pull_request_run():
    concurrency = _workflow("codeql.yml")["concurrency"]
    assert concurrency == {
        "group": "codeql-${{ github.event_name }}-${{ github.ref }}",
        "cancel-in-progress": "${{ github.event_name == 'pull_request' }}",
    }


def test_the_verify_command_pins_the_signing_workflow_and_a_release_tag():
    security = (REPO / "SECURITY.md").read_text()
    commands = [line.strip() for line in security.splitlines() if "gh attestation verify" in line]
    assert len(commands) == 2
    for command in commands:
        assert "--signer-workflow vecten/vecten-open/.github/workflows/publish.yml" in command
        assert "--source-ref refs/tags/v" in command
