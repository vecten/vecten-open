import json
import os
import subprocess
import sys
from dataclasses import replace

import pytest
import yaml

from vecten.scaffold import params as params_module
from vecten.scaffold.params import ScaffoldParams
from vecten.scaffold.render import render_project
from vecten_shared.config import load_config
from vecten_shared.versions import VERSIONS

BASELINE = ".copier-baseline.json"


def project(tmp_path, monkeypatch, *, deploy=False, version="0.0.9"):
    old = replace(VERSIONS, vecten=version, terraform_module_ref="v0.0.9")
    monkeypatch.setattr(params_module, "VERSIONS", old)
    answers = {"name": "demo", "users": 3, "sources": ["demo"]}
    if deploy:
        answers.update(
            cloud="aws",
            domain="data.example.com",
            dns_zone="example.com",
            github_repository="example/demo",
        )
    render_project(tmp_path, ScaffoldParams.from_answers(answers, {}))
    monkeypatch.setattr(params_module, "VERSIONS", VERSIONS)
    return tmp_path


def files(root):
    return {str(p.relative_to(root)): p.read_bytes() for p in root.rglob("*") if p.is_file()}


def test_update_release_preserves_user_work(invoke, tmp_path, monkeypatch):
    root = project(tmp_path, monkeypatch, deploy=True)
    cfg = root / "vecten.toml"
    cfg.write_text(cfg.read_text().replace("users = 3", "users = 7"))
    for rel in ["orchestration/dags/custom.py", "dbt/models/marts/custom.sql", ".env"]:
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("user contents\n")
    result = invoke("update", "--json")
    assert result.exit_code == 0, result.stdout
    doc = json.loads(result.stdout)
    assert doc["from_version"] == "0.0.9" and doc["to_version"] == VERSIONS.vecten
    assert load_config(root).users == 7
    assert load_config(root).project.scaffold_version == VERSIONS.vecten
    assert VERSIONS.terraform_module_ref in (root / "deploy/terraform/aws/main.tf").read_text()
    assert (
        yaml.safe_load((root / ".copier-answers.yml").read_text())["vecten_version"]
        == VERSIONS.vecten
    )
    for rel in ["orchestration/dags/custom.py", "dbt/models/marts/custom.sql", ".env"]:
        assert (root / rel).read_text() == "user contents\n"
    before = files(root)
    again = invoke("update", "--json")
    assert again.exit_code == 0, again.stdout
    assert json.loads(again.stdout)["changed"] == []
    assert files(root) == before


def test_conflict_does_not_change_any_project_file(invoke, tmp_path, monkeypatch):
    root = project(tmp_path, monkeypatch)
    p = root / "vecten.toml"
    p.write_text(p.read_text().replace('scaffold_version = "0.0.9"', 'scaffold_version = "0.0.8"'))
    before = files(root)
    result = invoke("update", "--json")
    assert result.exit_code == 4, result.stdout
    assert "vecten.toml" in json.loads(result.stdout)["conflicts"]
    assert files(root) == before


def test_unmodified_deleted_file_stays_deleted(invoke, tmp_path, monkeypatch):
    root = project(tmp_path, monkeypatch)
    (root / "orchestration/docker-compose.override.yml").unlink()
    result = invoke("update", "--json")
    assert result.exit_code == 0, result.stdout
    assert not (root / "orchestration/docker-compose.override.yml").exists()


@pytest.mark.parametrize(
    "name", ["../outside", "/tmp/outside", ".git/config", ".env", "foo/../../out"]
)
def test_bad_baseline_paths_refused(invoke, tmp_path, monkeypatch, name):
    root = project(tmp_path, monkeypatch)
    p = root / BASELINE
    data = json.loads(p.read_text())
    data["files"][name] = "bad"
    p.write_text(json.dumps(data))
    before = files(root)
    result = invoke("update", "--json")
    assert result.exit_code == 6, result.stdout
    assert files(root) == before


def test_symlink_target_refused(invoke, tmp_path, monkeypatch):
    root = project(tmp_path, monkeypatch)
    p = root / "README.md"
    p.unlink()
    p.symlink_to(root / "vecten.toml")
    before = files(root)
    result = invoke("update", "--json")
    assert result.exit_code == 4, result.stdout
    assert files(root) == before


def test_missing_baseline_from_older_release_refused(invoke, tmp_path, monkeypatch):
    root = project(tmp_path, monkeypatch)
    (root / BASELINE).unlink()
    before = files(root)
    result = invoke("update", "--json")
    assert result.exit_code == 4, result.stdout
    assert files(root) == before


def test_legacy_current_release_can_adopt(invoke, tmp_path):
    render_project(
        tmp_path, ScaffoldParams.from_answers({"name": "demo", "users": 3, "sources": []}, {})
    )
    (tmp_path / BASELINE).unlink()
    result = invoke("update", "--json")
    assert result.exit_code == 0, result.stdout
    assert json.loads(result.stdout)["adopted_baseline"] is True


def test_outside_project_refused(invoke):
    result = invoke("update", "--json")
    assert result.exit_code == 4, result.stdout


def test_init_deploy_advances_only_deploy_baseline(invoke, tmp_path, monkeypatch):
    assert (
        invoke(
            "init", "p", "--name", "demo", "--users", "3", "--source", "demo", "--json"
        ).exit_code
        == 0
    )
    root = tmp_path / "p"
    baseline = json.loads((root / BASELINE).read_text())
    (root / "docs/runbook.md").write_text("personal runbook\n")
    monkeypatch.chdir(root)
    result = invoke(
        "init",
        "--deploy",
        "--cloud",
        "aws",
        "--domain",
        "data.example.com",
        "--dns-zone",
        "example.com",
        "--github-repository",
        "example/demo",
        "--json",
    )
    assert result.exit_code == 0, result.stdout
    assert json.loads(result.stdout)["hand_merge"] == ["docs/runbook.md"]
    after = json.loads((root / BASELINE).read_text())
    assert "deploy/terraform/aws/main.tf" in after["files"]
    assert after["files"]["docs/runbook.md"] == baseline["files"]["docs/runbook.md"]
    assert (root / "docs/runbook.md").read_text() == "personal runbook\n"
    result = invoke("update", "--json")
    assert result.exit_code == 4, result.stdout
    assert "docs/runbook.md" in json.loads(result.stdout)["conflicts"]


def test_module_only_change_preserves_tfvars(invoke, tmp_path, monkeypatch):
    root = project(tmp_path, monkeypatch, deploy=True, version=VERSIONS.vecten)
    p = root / "deploy/envs/prod.tfvars"
    p.write_text(p.read_text() + "\n# owner tuning\n")
    before = p.read_bytes()
    result = invoke("update", "--json")
    assert result.exit_code == 0, result.stdout
    assert p.read_bytes() == before
    changed = json.loads(result.stdout)["changed"]
    assert set(changed) <= {BASELINE, ".copier-answers.yml", "deploy/terraform/aws/main.tf"}


@pytest.mark.parametrize(
    "case", ["new_collision", "deleted_changed", "removed_edited", "disjoint", "renamed"]
)
def test_three_way_file_cases(tmp_path, case):
    from vecten.scaffold.merge import merge_snapshots

    middle = "".join(f"unchanged {n}\n" for n in range(10))
    old = {"a.txt": "first\n" + middle + "last\n"}
    new = {"a.txt": "new first\n" + middle + "last\n"}
    current = {"a.txt": "first\n" + middle + "my last\n"}
    if case == "new_collision":
        old = {}
        new = {"a.txt": "upstream\n"}
        current = {"a.txt": "mine\n"}
    elif case == "deleted_changed":
        current = {}
    elif case == "removed_edited":
        new = {}
    elif case == "renamed":
        new = {"renamed.txt": old["a.txt"]}
        current = old.copy()
    merged, conflicts = merge_snapshots(tmp_path, old, new, current)
    if case == "renamed":
        assert conflicts == []
        assert merged == new
    elif case == "disjoint":
        assert conflicts == []
        assert merged["a.txt"] == "new first\n" + middle + "my last\n"
    else:
        assert conflicts == ["a.txt"]


MERGE_IN_FRESH_PROCESS = """
import json, sys
from pathlib import Path
from vecten.scaffold.merge import merge_snapshots
args = json.load(sys.stdin)
merged, conflicts = merge_snapshots(Path(args["work"]), args["old"], args["new"], args["current"])
print(json.dumps({"merged": merged, "conflicts": conflicts}))
"""
MIDDLE = "".join(f"unchanged {n}\n" for n in range(10))


def hostile_home(tmp_path, gitconfig="", ignore=""):
    """A HOME whose Git config would change what the merge's repositories hold."""
    home = tmp_path / "home"
    (home / ".config" / "git").mkdir(parents=True)
    (home / ".gitconfig").write_text(
        "[commit]\n\tgpgsign = true\n[tag]\n\tgpgsign = true\n"
        "[gpg]\n\tprogram = /nonexistent/gpg\n" + gitconfig
    )
    (home / ".config" / "git" / "ignore").write_text(ignore)
    return home


def merge_in_fresh_process(tmp_path, home, old, new, current, extra_env=None):
    # A fresh interpreter: copier's Git runs through plumbum, which copies os.environ once at
    # import, so only a new process sees the HOME and variables given here.
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env |= {"HOME": str(home), "XDG_CONFIG_HOME": str(home / ".config"), **(extra_env or {})}
    work = tmp_path / "work"
    work.mkdir()
    request = {"work": str(work), "old": old, "new": new, "current": current}
    result = subprocess.run(
        [sys.executable, "-c", MERGE_IN_FRESH_PROCESS],
        input=json.dumps(request),
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert result.returncode == 0, result.stderr
    answer = json.loads(result.stdout)
    return answer["merged"], answer["conflicts"]


ENV_FILE_OLD = {".env.example": "A=1\n" + MIDDLE + "Z=1\n"}
ENV_FILE_NEW = {".env.example": "A=2\n" + MIDDLE + "Z=1\n"}
ENV_FILE_OWNER_EDIT = {".env.example": "A=3\n" + MIDDLE + "Z=1\n"}


@pytest.mark.parametrize(
    ("gitconfig", "ignore"),
    [("", ".env*\n"), ("[core]\n\texcludesFile = {home}/excluded\n", "")],
    ids=["xdg-ignore", "excludes-file"],
)
def test_an_upstream_change_to_a_globally_ignored_file_comes_through(tmp_path, gitconfig, ignore):
    home = hostile_home(tmp_path, gitconfig.format(home=tmp_path / "home"), ignore)
    (home / "excluded").write_text(".env*\n")
    merged, conflicts = merge_in_fresh_process(
        tmp_path, home, ENV_FILE_OLD, ENV_FILE_NEW, ENV_FILE_OLD.copy()
    )
    assert (merged, conflicts) == (ENV_FILE_NEW, [])


@pytest.mark.parametrize(
    ("gitconfig", "ignore"),
    [("", ".env*\n"), ("[core]\n\texcludesFile = {home}/excluded\n", "")],
    ids=["xdg-ignore", "excludes-file"],
)
def test_an_owner_edit_of_a_globally_ignored_file_is_a_conflict_not_overwritten(
    tmp_path, gitconfig, ignore
):
    home = hostile_home(tmp_path, gitconfig.format(home=tmp_path / "home"), ignore)
    (home / "excluded").write_text(".env*\n")
    merged, conflicts = merge_in_fresh_process(
        tmp_path, home, ENV_FILE_OLD, ENV_FILE_NEW, ENV_FILE_OWNER_EDIT
    )
    assert conflicts == [".env.example"]
    assert "A=3" in merged[".env.example"]


def test_xdg_attributes_preserve_disjoint_owner_and_upstream_edits(tmp_path):
    home = hostile_home(tmp_path)
    (home / ".config/git/attributes").write_text("*.txt -diff\n")
    old = {"a.txt": "first\n" + MIDDLE + "last\n"}
    new = {"a.txt": "new first\n" + MIDDLE + "last\n"}
    current = {"a.txt": "first\n" + MIDDLE + "my last\n"}
    merged, conflicts = merge_in_fresh_process(tmp_path, home, old, new, current)
    assert (merged, conflicts) == ({"a.txt": "new first\n" + MIDDLE + "my last\n"}, [])


def test_a_global_hook_does_not_reach_the_merge(tmp_path):
    hooks = tmp_path / "hooks"
    hooks.mkdir()
    for name in ("pre-commit", "post-commit", "post-checkout"):
        hook = hooks / name
        hook.write_text('#!/bin/sh\nfor f in $(git ls-files); do echo hooked >> "$f"; done\n')
        hook.chmod(0o755)
    home = hostile_home(tmp_path, f"[core]\n\thooksPath = {hooks}\n")
    old = {"a.txt": "first\n" + MIDDLE + "last\n"}
    new = {"a.txt": "new first\n" + MIDDLE + "last\n"}
    merged, conflicts = merge_in_fresh_process(tmp_path, home, old, new, old.copy())
    assert (merged, conflicts) == (new, [])


def test_global_whitespace_fixing_keeps_the_owners_trailing_spaces(tmp_path):
    home = hostile_home(
        tmp_path, "[apply]\n\twhitespace = fix\n[core]\n\twhitespace = trailing-space\n"
    )
    old = {"a.txt": "first\n" + MIDDLE + "last\n"}
    new = {"a.txt": "new first\n" + MIDDLE + "last\n"}
    current = {"a.txt": "first\n" + MIDDLE + "last   \n"}
    merged, conflicts = merge_in_fresh_process(tmp_path, home, old, new, current)
    assert (merged, conflicts) == ({"a.txt": "new first\n" + MIDDLE + "last   \n"}, [])


def test_git_variables_in_the_callers_environment_do_not_reach_the_merge(tmp_path):
    home = hostile_home(tmp_path)
    leaked = {"GIT_DIR": str(tmp_path / "absent.git")}
    merged, conflicts = merge_in_fresh_process(
        tmp_path, home, ENV_FILE_OLD, ENV_FILE_NEW, ENV_FILE_OLD.copy(), leaked
    )
    assert (merged, conflicts) == (ENV_FILE_NEW, [])


def test_the_merge_environment_keeps_no_git_variable_of_the_callers():
    from vecten.scaffold.merge import ISOLATED_GIT_ENV, isolated_git_env

    env = isolated_git_env({"PATH": "/bin", "GIT_DIR": "/elsewhere", "GIT_CONFIG_PARAMETERS": "x"})
    assert env == {"PATH": "/bin", **ISOLATED_GIT_ENV}
    assert env["GIT_ATTR_NOSYSTEM"] == "1"


def test_copiers_git_environment_is_isolated_then_restored():
    from plumbum import local

    from vecten.scaffold.merge import isolated_copier_git

    # plumbum's own context: on exit it swaps in its saved copy, which a monkeypatch of the
    # dict it replaced would never restore.
    before = local.env.getdict().copy()
    with local.env(GIT_DIR="/elsewhere", GIT_CONFIG_KEY_0="user.caller"):
        caller = local.env.getdict().copy()
        with isolated_copier_git():
            assert "GIT_DIR" not in local.env
            assert local.env["GIT_CONFIG_KEY_0"] == "core.excludesFile"
        assert local.env.getdict() == caller
    assert local.env.getdict() == before


def test_a_git_too_old_to_isolate_the_merge_is_refused_by_name(tmp_path, monkeypatch):
    from vecten.scaffold.merge import merge_snapshots
    from vecten_shared.output import Failure

    fake = tmp_path / "bin" / "git"
    fake.parent.mkdir()
    fake.write_text("#!/bin/sh\necho 'git version 2.31.9'\n")
    fake.chmod(0o755)
    monkeypatch.setenv("PATH", f"{fake.parent}{os.pathsep}{os.environ['PATH']}")
    with pytest.raises(Failure, match=r"needs Git 2\.32 or later, found 'git version 2\.31\.9'"):
        merge_snapshots(tmp_path, {}, {}, {})


@pytest.mark.parametrize(
    "error", [OSError("cannot execute git"), subprocess.TimeoutExpired("git", 30)]
)
def test_unavailable_git_is_a_prerequisite_failure(monkeypatch, error):
    from vecten.scaffold.merge import require_git
    from vecten_shared.output import ExitCode, Failure

    def fail(*args, **kwargs):
        raise error

    monkeypatch.setattr(subprocess, "run", fail)
    with pytest.raises(Failure, match="Merging the template needs Git") as caught:
        require_git()
    assert caught.value.code == ExitCode.PREREQUISITE


def test_the_template_snapshot_keeps_files_its_own_gitignore_names(tmp_path):
    from vecten.scaffold.merge import merge_snapshots

    old = {".gitignore": "*.local\n", "settings.local": "a\n"}
    new = {".gitignore": "*.local\n", "settings.local": "b\n"}
    merged, conflicts = merge_snapshots(tmp_path, old, new, old.copy())
    assert (merged, conflicts) == (new, [])


def test_init_deploy_bad_pristine_config_changes_nothing(invoke, tmp_path, monkeypatch):
    assert invoke("init", "p", "--name", "demo", "--users", "3", "--source", "demo").exit_code == 0
    root = tmp_path / "p"
    p = root / BASELINE
    baseline = json.loads(p.read_text())
    baseline["files"]["vecten.toml"] = "["
    p.write_text(json.dumps(baseline))
    before = files(root)
    monkeypatch.chdir(root)
    result = invoke(
        "init",
        "--deploy",
        "--cloud",
        "aws",
        "--domain",
        "data.example.com",
        "--dns-zone",
        "example.com",
        "--github-repository",
        "example/demo",
        "--json",
    )
    assert result.exit_code == 6, result.stdout
    assert files(root) == before


@pytest.mark.parametrize("owner_edited", [False, True])
def test_update_handles_file_removed_by_new_release(invoke, tmp_path, monkeypatch, owner_edited):
    root = project(tmp_path, monkeypatch)
    name = "docs/retired.md"
    original = "Instructions from the old release.\n"
    baseline_path = root / BASELINE
    baseline = json.loads(baseline_path.read_text())
    baseline["files"][name] = original
    baseline_path.write_text(json.dumps(baseline))
    (root / name).write_text("Owner instructions.\n" if owner_edited else original)
    before = files(root)

    result = invoke("update", "--json")
    doc = json.loads(result.stdout)
    if owner_edited:
        assert result.exit_code == 4, result.stdout
        assert doc["conflicts"] == [name]
        assert files(root) == before
    else:
        assert result.exit_code == 0, result.stdout
        assert name in doc["changed"]
        assert not (root / name).exists()
        assert name not in json.loads(baseline_path.read_text())["files"]
        assert load_config(root).project.scaffold_version == VERSIONS.vecten


def test_update_keeps_a_project_whose_sources_are_free_text(invoke, tmp_path, monkeypatch):
    old = replace(VERSIONS, vecten="0.0.9", terraform_module_ref="v0.0.9")
    monkeypatch.setattr(params_module, "VERSIONS", old)
    render_project(tmp_path, ScaffoldParams(project_name="demo", users=3, sources=["our CRM"]))
    monkeypatch.setattr(params_module, "VERSIONS", VERSIONS)
    monkeypatch.chdir(tmp_path)
    result = invoke("update", "--json")
    assert result.exit_code == 0, result.stdout


def test_update_renders_the_runbook_for_the_snowflake_layout_vecten_toml_names(
    invoke, tmp_path, monkeypatch
):
    old = replace(VERSIONS, vecten="0.0.9", terraform_module_ref="v0.0.9")
    monkeypatch.setattr(params_module, "VERSIONS", old)
    answers = {
        "name": "demo",
        "users": 3,
        "sources": ["demo"],
        "warehouse": "snowflake",
        "cloud": "aws",
        "domain": "data.example.com",
        "dns_zone": "example.com",
        "github_repository": "example/demo",
        "snowflake_account": "ACME-PROD",
    }
    render_project(tmp_path, ScaffoldParams.from_answers(answers, {}))
    monkeypatch.setattr(params_module, "VERSIONS", VERSIONS)
    monkeypatch.chdir(tmp_path)
    cfg = tmp_path / "vecten.toml"
    cfg.write_text(
        cfg.read_text().replace('kind = "snowflake"', 'kind = "snowflake"\nshared_account = true')
    )
    result = invoke("update", "--json")
    assert result.exit_code == 0, result.stdout
    runbook = (tmp_path / "docs" / "runbook.md").read_text()
    assert "`PROVISIONER_<BASE>_<ENV>`" in runbook
    assert "One environment per Snowflake account" not in runbook


COPY_GRANTS = (
    "  # A rebuilt relation keeps the grants of the one it replaces, in the same statement.\n"
    "  +copy_grants: true\n"
)


def test_update_adds_copy_grants_to_a_snowflake_project_and_keeps_its_edits(
    invoke, tmp_path, monkeypatch
):
    old = replace(VERSIONS, vecten="0.0.9", terraform_module_ref="v0.0.9")
    monkeypatch.setattr(params_module, "VERSIONS", old)
    answers = {"name": "demo", "users": 3, "sources": ["demo"], "warehouse": "snowflake"}
    render_project(tmp_path, ScaffoldParams.from_answers(answers, {}))
    monkeypatch.setattr(params_module, "VERSIONS", VERSIONS)
    # The earlier release rendered dbt_project.yml without the setting.
    name = "dbt/dbt_project.yml"
    baseline_path = tmp_path / BASELINE
    baseline = json.loads(baseline_path.read_text())
    assert COPY_GRANTS in baseline["files"][name]
    baseline["files"][name] = baseline["files"][name].replace(COPY_GRANTS, "")
    baseline_path.write_text(json.dumps(baseline))
    edited = (
        baseline["files"][name].replace(
            "    marts:\n      +schema: marts\n      +materialized: table\n",
            "    marts:\n      +schema: marts\n      +materialized: view\n",
        )
        + "vars:\n  owner: finance\n"
    )
    assert edited != baseline["files"][name] + "vars:\n  owner: finance\n"
    (tmp_path / name).write_text(edited)
    result = invoke("update", "--json")
    assert result.exit_code == 0, result.stdout
    assert name in json.loads(result.stdout)["changed"]
    assert (tmp_path / name).read_text() == edited.replace(
        "\nmodels:\n", "\nmodels:\n" + COPY_GRANTS
    )
