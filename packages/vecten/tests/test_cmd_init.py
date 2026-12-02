import json
import subprocess

import pytest
import yaml

from vecten.knowhow import load_skill, skill_names
from vecten.knowhow.mcp_servers import mcp_servers_document
from vecten_shared.config import load_config

LOCAL = ("--name", "acme", "--users", "8", "--source", "hubspot", "--source", "stripe")
DEPLOY = (
    "--cloud",
    "aws",
    "--domain",
    "data.acme.com",
    "--dns-zone",
    "acme.com",
    "--github-repository",
    "acme/data",
)


def test_complete_intake_renders_with_deploy_layer(invoke, workdir):
    r = invoke("init", "my-project", *LOCAL, *DEPLOY, "--json")
    assert r.exit_code == 0, r.stdout
    doc = json.loads(r.stdout)
    assert doc["deploy_layer"] is True and doc["components"] == ["platform", "mcp"]
    proj = workdir / "my-project"
    cfg = load_config(proj)
    assert cfg.deploy is not None
    assert cfg.wanted == ["hubspot", "stripe"] and cfg.deploy.cloud == "aws"
    assert (proj / "deploy" / "envs" / "prod.tfvars").is_file()
    assert (proj / ".copier-answers.yml").is_file()


@pytest.mark.parametrize("answer", ["yes", "no"])
def test_init_renders_the_snowflake_layout_from_the_recorded_answer(
    invoke, workdir, monkeypatch, answer
):
    recorded = invoke("answer", "snowflake_shared_account", answer)
    assert recorded.exit_code == 0, recorded.stdout
    result = invoke("init", "p", *LOCAL, *DEPLOY, "--warehouse", "snowflake")
    assert result.exit_code == 0, result.stdout
    root = workdir / "p"
    runbook_path = root / "docs" / "runbook.md"
    runbook = runbook_path.read_text()
    assert load_config(root).warehouse.shared_account is (answer == "yes")
    assert ("This project's Snowflake account is shared" in runbook) == (answer == "yes")
    assert ("One environment per Snowflake account" in runbook) == (answer == "no")
    monkeypatch.chdir(root)
    updated = invoke("update", "--json")
    assert updated.exit_code == 0, updated.stdout
    assert runbook_path.read_text() == runbook


def test_size_from_users(invoke, workdir):
    invoke("init", "p", "--name", "acme", "--users", "30", "--source", "hubspot", "--json")
    assert load_config(workdir / "p").size == "medium"


def test_local_answers_only_renders_without_deploy(invoke, workdir):
    r = invoke("init", "p", *LOCAL, "--json")
    assert r.exit_code == 0
    assert json.loads(r.stdout)["deploy_layer"] is False
    assert not (workdir / "p" / "deploy").exists()
    workflows = workdir / "p" / ".github" / "workflows"
    assert sorted(p.name for p in workflows.iterdir()) == ["ci.yml"]


def test_missing_users_named_and_nothing_rendered(invoke, workdir):
    r = invoke("init", "p", "--name", "acme", "--source", "hubspot", "--json")
    assert r.exit_code == 2
    assert "users" in json.loads(r.stdout)["error"]
    assert not (workdir / "p").exists()


def test_answers_file(invoke, workdir):
    (workdir / "answers.yml").write_text(
        yaml.safe_dump(
            {
                "name": "acme",
                "users": 4,
                "sources": ["hubspot"],
                "cloud": "scaleway",
                "domain": "d.acme.com",
                "dns_zone": "acme.com",
                "github_repository": "acme/d",
            }
        )
    )
    r = invoke("init", "p", "--answers-file", "answers.yml", "--json")
    assert r.exit_code == 0, r.stdout
    deploy = load_config(workdir / "p").deploy
    assert deploy is not None
    assert deploy.region == "fr-par"


def test_init_reads_recorded_answers(invoke, workdir):
    for k, v in (("name", "acme"), ("users", "4"), ("sources", "hubspot")):
        invoke("answer", k, v)
    r = invoke("init", "--json")
    assert r.exit_code == 0, r.stdout
    assert load_config(workdir).wanted == ["hubspot"]
    assert (workdir / "vecten-answers.yml").is_file()


def test_init_renders_locally_after_a_declined_cloud(invoke, workdir):
    for k, v in (("name", "acme"), ("users", "4"), ("sources", "hubspot"), ("cloud", "none")):
        assert invoke("answer", k, v).exit_code == 0
    r = invoke("init", "--json")
    assert r.exit_code == 0, r.stdout
    assert json.loads(r.stdout)["deploy_layer"] is False
    assert load_config(workdir).deploy is None


def test_existing_warehouse_mcp_only(invoke, workdir):
    r = invoke(
        "init",
        "p",
        "--name",
        "acme",
        "--users",
        "4",
        "--has-warehouse",
        "yes",
        "--warehouse-url",
        "postgres://host:5432/dw",
        "--json",
    )
    assert r.exit_code == 0, r.stdout
    cfg = load_config(workdir / "p")
    assert cfg.components == ["mcp"] and cfg.warehouse.existing and cfg.warehouse.host == "host"
    assert not (workdir / "p" / "connectors").exists()


def test_init_over_an_existing_warehouse_states_the_served_schemas(invoke, workdir):
    r = invoke(
        "init",
        "p",
        "--name",
        "acme",
        "--users",
        "4",
        "--has-warehouse",
        "yes",
        "--warehouse-url",
        "postgres://host:5432/dw",
    )
    assert r.exit_code == 0, r.stdout
    assert "the MCP serves the core and marts schemas of dw" in r.stdout
    r = invoke("init", "q", "--name", "acme", "--users", "4", "--source", "hubspot")
    assert r.exit_code == 0, r.stdout
    assert "core and marts" not in r.stdout


def test_password_in_url_refused(invoke, workdir):
    r = invoke(
        "init",
        "p",
        "--name",
        "acme",
        "--users",
        "4",
        "--has-warehouse",
        "yes",
        "--warehouse-url",
        "postgres://admin:secret@host/dw",
        "--json",
    )
    assert r.exit_code == 2 and "secret set" in json.loads(r.stdout)["error"]
    assert not (workdir / "p").exists()


def test_source_with_existing_warehouse_refused(invoke, workdir):
    r = invoke(
        "init",
        "p",
        "--name",
        "acme",
        "--users",
        "4",
        "--has-warehouse",
        "yes",
        "--warehouse-url",
        "postgres://host/dw",
        "--source",
        "hubspot",
        "--json",
    )
    assert r.exit_code == 2 and "platform" in json.loads(r.stdout)["error"]
    assert not (workdir / "p").exists()


def test_minimal_profile_mcp_only(invoke, workdir):
    r = invoke(
        "init",
        "p",
        "--name",
        "acme",
        "--users",
        "4",
        "--source",
        "hubspot",
        "--components",
        "mcp",
        "--profile",
        "minimal",
        *DEPLOY,
        "--json",
    )
    assert r.exit_code == 0, r.stdout
    text = (workdir / "p" / "deploy" / "envs" / "prod.tfvars").read_text()
    assert 'profile           = "minimal"' in text and 'components        = ["mcp"]' in text


def test_unsupported_cloud_and_warehouse(invoke):
    r = invoke("init", "p", *LOCAL, "--cloud", "digitalocean", "--json")
    assert r.exit_code == 2
    error = json.loads(r.stdout)["error"]
    assert "digitalocean" in error and "aws" in error and "scaleway" in error
    r = invoke("init", "p", *LOCAL, "--warehouse", "bigquery", "--json")
    assert r.exit_code == 2
    error = json.loads(r.stdout)["error"]
    assert "bigquery" in error and "postgres" in error and "snowflake" in error


def test_non_numeric_users_refused_as_json(invoke, workdir):
    r = invoke("init", "p", "--name", "acme", "--users", "abc", "--source", "hubspot", "--json")
    assert r.exit_code == 2
    assert "users" in json.loads(r.stdout)["error"]
    assert not (workdir / "p").exists()


def test_failed_render_removes_directory_init_created(invoke, workdir, monkeypatch):
    def broken_render(target, params):
        target.mkdir(parents=True)
        (target / "partial.txt").write_text("x")
        raise RuntimeError("copier failed")

    monkeypatch.setattr("vecten.cli.commands.init.render_project", broken_render)
    r = invoke("init", "p", *LOCAL, "--json")
    assert r.exit_code == 1
    assert not (workdir / "p").exists()


def test_failed_render_keeps_directory_that_existed(invoke, workdir, monkeypatch):
    def broken_render(target, params):
        raise RuntimeError("copier failed")

    (workdir / "p").mkdir()
    monkeypatch.setattr("vecten.cli.commands.init.render_project", broken_render)
    r = invoke("init", "p", *LOCAL, "--json")
    assert r.exit_code == 1
    assert (workdir / "p").is_dir()


def test_guide_initializes_in_the_session_directory(invoke, workdir):
    claude = workdir / ".claude"
    (claude / ".cc-writes").mkdir(parents=True)
    settings = claude / "settings.local.json"
    settings.write_text('{"permissions": {}}')
    finder = workdir / ".DS_Store"
    finder.write_bytes(b"finder metadata")
    for key, value in (
        ("has_warehouse", "no"),
        ("sources", "start empty"),
        ("warehouse", "postgres"),
        ("name", "acme-data-warehouse"),
        ("users", "4"),
    ):
        (item,) = json.loads(invoke("next", "--json").stdout)["items"]
        assert item["answer_keys"] == [key]
        if key == "name":
            assert all(
                word in item["title"] for word in ("lowercase", "63", "starting with a letter")
            )
            assert invoke("answer", key, "Acme Data Warehouse").exit_code == 2
            assert json.loads(invoke("next", "--json").stdout)["items"] == [item]
        assert invoke("answer", key, value).exit_code == 0

    answers = workdir / "vecten-answers.yml"
    recorded = answers.read_bytes()
    (item,) = json.loads(invoke("next", "--json").stdout)["items"]
    assert item["resolution"] == "vecten init"
    result = invoke("init", "--json")
    assert result.exit_code == 0, result.stdout
    doc = json.loads(result.stdout)
    assert doc["project_dir"] == str(workdir.resolve())
    assert load_config(workdir).project.name == "acme-data-warehouse"
    assert (workdir / ".mcp.json").is_file() and (workdir / "CLAUDE.md").is_file()
    assert {p.name for p in claude.iterdir()} == {".cc-writes", "settings.local.json"}
    assert not list((claude / ".cc-writes").iterdir())
    assert settings.read_text() == '{"permissions": {}}'
    assert finder.read_bytes() == b"finder metadata"
    assert answers.read_bytes() == recorded
    expected = sum(
        p.is_file()
        for p in workdir.rglob("*")
        if p.relative_to(workdir).parts[0] not in {".claude", ".DS_Store", ".vecten", answers.name}
    )
    assert doc["files"] == expected

    (claude / ".cc-writes" / "session.log").touch()
    (claude / "settings.json").write_text("{}")
    subprocess.run(["git", "init", "-q"], cwd=workdir, check=True)
    git = ["git", "-c", "core.excludesFile=/dev/null"]
    subprocess.run([*git, "add", "-A"], cwd=workdir, check=True)
    staged = subprocess.check_output([*git, "ls-files"], cwd=workdir, text=True).splitlines()
    assert ".claude/settings.json" in staged
    local_files = {".DS_Store", ".claude/settings.local.json", ".claude/.cc-writes/session.log"}
    assert local_files.isdisjoint(staged)


def test_init_refuses_non_empty_target(invoke, workdir):
    target = workdir / "p"
    (target / ".git").mkdir(parents=True)
    (target / ".claude").mkdir()
    (target / "notes.txt").write_text("x")
    result = invoke("init", "p", *LOCAL, "--json")
    assert result.exit_code == 4, result.stdout
    error = json.loads(result.stdout)["error"]
    assert "notes.txt" in error and ".git" in error and ".claude" not in error
    assert (target / "notes.txt").read_text() == "x"
    assert not (target / "vecten.toml").exists()


def test_init_only_allows_metadata_with_the_expected_file_type(invoke, workdir):
    (workdir / ".claude").touch()
    (workdir / ".DS_Store").mkdir()
    result = invoke("init", *LOCAL, "--json")
    assert result.exit_code == 4, result.stdout
    error = json.loads(result.stdout)["error"]
    assert ".claude" in error and ".DS_Store" in error


@pytest.mark.parametrize(
    "args",
    [
        LOCAL,
        (
            "--name",
            "acme",
            "--users",
            "3",
            "--has-warehouse",
            "yes",
            "--warehouse-url",
            "postgres://dw:5432/a",
        ),
    ],
    ids=["platform", "mcp-only"],
)
def test_init_vendors_the_skills_and_mcp_json(invoke, workdir, args):
    r = invoke("init", "p", *args, "--json")
    assert r.exit_code == 0, r.stdout
    proj = workdir / "p"
    for name in skill_names():
        assert (proj / "skills" / name / "SKILL.md").read_text(encoding="utf-8") == load_skill(name)
    if "--source" in args:
        mcp = json.loads((proj / ".mcp.json").read_text(encoding="utf-8"))
        assert mcp == mcp_servers_document()
    else:
        assert not (proj / ".mcp.json").exists()


@pytest.mark.parametrize("components", ["platform,mcp", "mcp"])
@pytest.mark.parametrize("json_output", [False, True])
def test_init_counts_each_rendered_file_once(invoke, workdir, components, json_output):
    flags = ["--json"] if json_output else []
    result = invoke("init", "p", *LOCAL, "--components", components, *flags)
    assert result.exit_code == 0, result.stdout
    root = workdir / "p"
    count = sum(p.is_file() for p in root.rglob("*") if ".vecten" not in p.relative_to(root).parts)
    record = json.loads((root / ".vecten/records/init.json").read_text())
    assert record["files"] == count
    if json_output:
        assert json.loads(result.stdout)["files"] == count
    else:
        assert f"rendered {count} files into" in result.stdout


def test_snowflake_account_renders_into_tfvars_and_vecten_toml(invoke, workdir):
    from vecten.deploy.tfvars import check_tfvars

    flags = ("--warehouse", "snowflake", "--snowflake-account", "ACME-PROD")
    r = invoke("init", "p", *LOCAL, *flags, *DEPLOY, "--json")
    assert r.exit_code == 0, r.stdout
    proj = workdir / "p"
    config = load_config(proj)
    assert config.warehouse.account == "ACME-PROD"
    assert 'snowflake_account = "ACME-PROD"' in (proj / "deploy/envs/prod.tfvars").read_text()
    assert check_tfvars(proj, config, "prod")["snowflake_account"] == "ACME-PROD"


@pytest.mark.parametrize(
    ("warehouse", "account"), [("snowflake", "xy12345.eu-central-1"), ("postgres", "ACME-PROD")]
)
def test_a_wrong_snowflake_account_is_usage_and_renders_nothing(
    invoke, workdir, warehouse, account
):
    flags = ("--warehouse", warehouse, "--snowflake-account", account)
    r = invoke("init", "p", *LOCAL, *flags, *DEPLOY, "--json")
    assert r.exit_code == 2, r.stdout
    assert not (workdir / "p").exists()


def test_init_refuses_a_free_text_source(invoke, workdir):
    r = invoke("init", "proj", "--name", "acme", "--users", "3", "--source", "our CRM")
    assert r.exit_code == 2
    assert "our CRM" in r.stdout + r.stderr
    assert not (workdir / "proj").exists()


def test_init_lowercases_source_names(invoke, workdir):
    r = invoke("init", "proj", "--name", "acme", "--users", "3", "--source", "HubSpot", "--json")
    assert r.exit_code == 0, r.stdout
    assert load_config(workdir / "proj").wanted == ["hubspot"]


def test_init_refuses_a_free_text_source_from_the_answers_file(invoke, workdir):
    (workdir / "vecten-answers.yml").write_text(
        yaml.safe_dump({"name": "acme", "users": 3, "sources": ["our CRM"]})
    )
    r = invoke("init", "proj", "--answers-file", "vecten-answers.yml")
    assert r.exit_code == 2
    assert not (workdir / "proj").exists()
