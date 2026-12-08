"""CI keeps the systemd test image in its cache, so the test rarely needs the Ubuntu archive."""

import re
from pathlib import Path

import yaml

REPO = Path(__file__).resolve().parents[3]
SYSTEMD_TEST = "packages/vecten/tests/test_service_guard_systemd_docker.py"
IMAGE_REPOSITORY = "vecten-test-systemd"


def _laptop_e2e_steps() -> list[dict]:
    workflow = yaml.safe_load((REPO / ".github" / "workflows" / "ci.yml").read_text())
    return workflow["jobs"]["laptop-e2e"]["steps"]


def test_the_cache_key_follows_the_module_that_holds_the_dockerfile():
    (cache,) = [s for s in _laptop_e2e_steps() if s.get("uses", "").startswith("actions/cache@")]
    assert f"hashFiles('{SYSTEMD_TEST}')" in cache["with"]["key"]
    assert "FROM ubuntu:" in (REPO / SYSTEMD_TEST).read_text()


def test_the_cached_image_is_the_one_the_test_builds():
    module = (REPO / SYSTEMD_TEST).read_text()
    assert re.search(rf'^IMAGE = f"{IMAGE_REPOSITORY}:', module, re.MULTILINE)
    scripts = "\n".join(step.get("run", "") for step in _laptop_e2e_steps())
    listing = "docker images --format '{{.Repository}}:{{.Tag}}' " + IMAGE_REPOSITORY
    assert listing in scripts


def test_the_dockerfile_retries_the_archive_and_fails_on_a_failed_update():
    module = (REPO / SYSTEMD_TEST).read_text()
    assert "apt-get -o Acquire::Retries=5 update --error-on=any" in module
    assert "apt-get -o Acquire::Retries=5 install" in module
