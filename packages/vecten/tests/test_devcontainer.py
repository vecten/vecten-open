import json
import re
from pathlib import Path

import pytest

REPO = Path(__file__).parents[3]
DEFAULT = REPO / ".devcontainer" / "devcontainer.json"
WITH_DOCKER = REPO / ".devcontainer" / "docker" / "devcontainer.json"
FEATURES = "ghcr.io/devcontainers/features"


def load(path):
    return json.loads(path.read_text())


def pin(name):
    return (REPO / name).read_text().strip()


@pytest.mark.parametrize("path", [DEFAULT, WITH_DOCKER], ids=["default", "docker"])
def test_toolchain_matches_the_repository_pins(path):
    config = load(path)
    features = config["features"]
    assert re.fullmatch(r"\S+/base:ubuntu-\d+\.\d+", config["image"])
    assert features[f"{FEATURES}/python:1"]["version"] == pin(".python-version")
    assert features[f"{FEATURES}/terraform:1"]["version"] == pin(".terraform-version")


@pytest.mark.parametrize("path", [DEFAULT, WITH_DOCKER], ids=["default", "docker"])
def test_setup_leaves_the_bind_mounted_checkout_alone(path):
    config = load(path)
    assert config["containerEnv"]["UV_PROJECT_ENVIRONMENT"].startswith("/home/vscode/")
    assert not re.search(r"make (setup|hooks)", config["postCreateCommand"])


def test_only_the_docker_config_adds_docker():
    default, with_docker = load(DEFAULT), load(WITH_DOCKER)
    assert not [name for name in default["features"] if "docker" in name]
    assert with_docker["features"].pop(f"{FEATURES}/docker-in-docker:2") == {}
    assert with_docker.pop("name") != default.pop("name")
    assert with_docker == default
