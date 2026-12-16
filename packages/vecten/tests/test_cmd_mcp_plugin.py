import json

from vecten.deploy.tfvars import env_tfvars_path
from vecten_shared.agent_guidance import ANSWER_GUIDANCE
from vecten_shared.config import load_config, save_config

from .fixture_project import render_fixture


def written(root, env):
    plugin = root / "plugins" / f"vecten-{env}"
    return {
        "marketplace": json.loads((root / ".claude-plugin" / "marketplace.json").read_text()),
        "manifest": json.loads((plugin / ".claude-plugin" / "plugin.json").read_text()),
        "mcp": json.loads((plugin / ".mcp.json").read_text()),
        "skill": (plugin / "skills" / "ask" / "SKILL.md").read_text(),
    }


def test_the_prod_plugin_connects_to_the_deployed_mcp_and_carries_the_guidance(
    invoke, tmp_path, monkeypatch
):
    root = render_fixture(tmp_path, "postgres", deploy=True)
    monkeypatch.chdir(root)
    result = invoke("mcp", "plugin", "--env", "prod", "--json")
    assert result.exit_code == 0, result.output
    files = written(root, "prod")
    assert files["mcp"] == {
        "mcpServers": {"vecten": {"type": "http", "url": "https://mcp.data.acme.com/mcp"}}
    }
    assert files["manifest"]["name"] == "vecten-prod"
    assert ANSWER_GUIDANCE in files["skill"]
    assert files["skill"].startswith("---\nname: ask\ndescription: ")
    project = load_config(root).project.name
    assert files["marketplace"]["name"] == f"{project}-vecten"
    assert [p["name"] for p in files["marketplace"]["plugins"]] == ["vecten-prod"]
    assert files["marketplace"]["plugins"][0]["source"] == "./plugins/vecten-prod"
    data = json.loads(result.stdout)
    assert data["plugin"] == "vecten-prod" and data["changed"] is True
    assert f"vecten-prod@{project}-vecten" in "\n".join(data["steps"])


def test_a_second_environment_is_listed_beside_the_first(invoke, tmp_path, monkeypatch):
    root = render_fixture(tmp_path, "postgres", deploy=True)
    prod = env_tfvars_path(root, "prod").read_text()
    staging = prod.replace('"prod"', '"staging"').replace('"data.acme.com"', '"staging.acme.com"')
    env_tfvars_path(root, "staging").write_text(staging)
    monkeypatch.chdir(root)
    assert invoke("mcp", "plugin", "--env", "prod").exit_code == 0
    assert invoke("mcp", "plugin", "--env", "staging").exit_code == 0
    files = written(root, "staging")
    assert [p["name"] for p in files["marketplace"]["plugins"]] == ["vecten-prod", "vecten-staging"]
    url = files["mcp"]["mcpServers"]["vecten"]["url"]
    assert url == "https://mcp.staging.acme.com/mcp"


def test_running_it_again_changes_nothing(invoke, tmp_path, monkeypatch):
    root = render_fixture(tmp_path, "postgres", deploy=True)
    monkeypatch.chdir(root)
    assert invoke("mcp", "plugin").exit_code == 0
    before = {p: p.read_bytes() for p in (root / "plugins").rglob("*") if p.is_file()}
    again = invoke("mcp", "plugin", "--json")
    assert again.exit_code == 0 and json.loads(again.stdout)["changed"] is False
    after = {p: p.read_bytes() for p in (root / "plugins").rglob("*") if p.is_file()}
    assert before == after


def test_the_local_stack_needs_no_deploy_layer(invoke, tmp_path, monkeypatch):
    root = render_fixture(tmp_path, "postgres")
    config = load_config(root)
    config.components = ["platform", "mcp"]
    save_config(root, config)
    assert config.deploy is None
    monkeypatch.chdir(root)
    result = invoke("mcp", "plugin", "--env", "local", "--json")
    assert result.exit_code == 0, result.output
    url = written(root, "local")["mcp"]["mcpServers"]["vecten"]["url"]
    assert url == "https://mcp.localhost:8443/mcp"


def test_refused_without_a_deploy_layer_or_the_mcp_component(invoke, tmp_path, monkeypatch):
    root = render_fixture(tmp_path, "postgres")
    monkeypatch.chdir(root)
    assert invoke("mcp", "plugin", "--env", "prod").exit_code == 4
    deployed = render_fixture(tmp_path / "deployed", "postgres", deploy=True)
    config = load_config(deployed)
    config.components = ["platform"]
    save_config(deployed, config)
    monkeypatch.chdir(deployed)
    refused = invoke("mcp", "plugin", "--json")
    assert refused.exit_code == 4 and "mcp" in json.loads(refused.stdout)["error"]
    assert not (deployed / "plugins").exists()
