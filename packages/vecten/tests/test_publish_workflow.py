import importlib.util
import json
import os
import re
import shutil
import subprocess
import tomllib
from pathlib import Path

import pytest
import yaml

REPO = Path(__file__).resolve().parents[3]
SCRIPT = REPO / "scripts/publish_target.py"
WORKFLOW_TEXT = (REPO / ".github/workflows/publish.yml").read_text()
WORKFLOW = yaml.safe_load(WORKFLOW_TEXT)
JOBS = WORKFLOW["jobs"]
PUBLISHING = {"packages", "images", "attest-images"}


def publish_target():
    spec = importlib.util.spec_from_file_location("publish_target", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def target(tag, version, on_main):
    return publish_target().target(tag, version, on_main)


def test_a_candidate_tag_targets_testpypi():
    assert target("v0.1.2rc1", "0.1.2rc1", on_main=False) == "candidate"
    assert target("v0.1.2rc1", "0.1.2rc1", on_main=True) == "candidate"


def test_a_release_tag_on_main_targets_pypi():
    assert target("v0.1.2", "0.1.2", on_main=True) == "release"


@pytest.mark.parametrize(
    "tag, version, on_main",
    [
        ("v0.1.2", "0.1.2", False),  # a release tag off main
        ("v0.1.2", "0.1.2rc1", True),  # the tag and the tree disagree
        ("v0.1.2rc1", "0.1.2", False),
        ("0.1.2", "0.1.2", True),  # no v
        ("v0.1.2.dev1", "0.1.2.dev1", True),  # neither a candidate nor a release
        ("v0.1", "0.1", True),
    ],
)
def test_everything_else_is_refused(tag, version, on_main):
    with pytest.raises(ValueError):
        target(tag, version, on_main)


def test_each_target_publishes_to_its_own_index():
    indexes = publish_target().INDEXES
    assert indexes == {
        "candidate": ("https://test.pypi.org/legacy/", "https://test.pypi.org/simple/"),
        "release": ("https://upload.pypi.org/legacy/", "https://pypi.org/simple/"),
    }


def git(root, *args):
    subprocess.run(
        [
            "git",
            "-c",
            "user.name=Test",
            "-c",
            "user.email=test@example.invalid",
            "-c",
            "commit.gpgsign=false",
            "-c",
            "core.hooksPath=/dev/null",
            *args,
        ],
        cwd=root,
        check=True,
        capture_output=True,
    )


def checkout(tmp_path, version, on_main):
    root = tmp_path / "repo"
    (root / "scripts").mkdir(parents=True)
    shutil.copy(SCRIPT, root / "scripts/publish_target.py")
    versions = root / "packages/vecten-shared/src/vecten_shared/versions.toml"
    versions.parent.mkdir(parents=True)
    versions.write_text(
        f'vecten = "{version}"\npython = "3.14"\n\n[images]\n'
        'airflow = "apache/airflow:9.8.7-python3.14"\nmcp_base = "python:3.14-slim"\n'
    )
    git(root, "init")
    git(root, "add", "--all")
    git(root, "commit", "-m", "tree")
    if on_main is None:
        return root
    git(root, "update-ref", "refs/remotes/origin/main", "HEAD")
    if not on_main:
        git(root, "commit", "--allow-empty", "-m", "off main")
    return root


def run_cli(root, tag):
    output = root.parent / "github_output"
    output.write_text("")
    env = {**os.environ, "GITHUB_OUTPUT": str(output)}
    result = subprocess.run(
        ["python3", "scripts/publish_target.py", tag],
        cwd=root,
        env=env,
        capture_output=True,
        text=True,
    )
    return result, output.read_text()


def test_the_cli_writes_a_release_target_for_a_release_tag_on_main(tmp_path):
    result, output = run_cli(checkout(tmp_path, "0.1.2", on_main=True), "v0.1.2")
    assert result.returncode == 0, result.stderr
    assert output.splitlines() == [
        "target=release",
        "index_url=https://upload.pypi.org/legacy/",
        "check_url=https://pypi.org/simple/",
        "version=0.1.2",
        "airflow_image=apache/airflow:9.8.7-python3.14",
        "airflow_version=9.8.7",
        "mcp_base_image=python:3.14-slim",
    ]


def test_the_cli_writes_a_candidate_target_off_main(tmp_path):
    result, output = run_cli(checkout(tmp_path, "0.1.2rc1", on_main=False), "v0.1.2rc1")
    assert result.returncode == 0, result.stderr
    assert "target=candidate" in output.splitlines()
    assert "index_url=https://test.pypi.org/legacy/" in output.splitlines()


@pytest.mark.parametrize(
    "version, on_main, tag, reason",
    [
        ("0.1.2", False, "v0.1.2", "not on main"),
        ("0.1.2rc1", True, "v0.1.2", "0.1.2rc1"),
        ("0.1.2", None, "v0.1.2", "git merge-base failed"),  # no origin/main to compare with
    ],
)
def test_the_cli_refuses_and_writes_nothing(tmp_path, version, on_main, tag, reason):
    result, output = run_cli(checkout(tmp_path, version, on_main), tag)
    assert result.returncode != 0
    assert reason in result.stderr
    assert output == ""


def test_the_workflow_runs_on_version_tags_only():
    assert WORKFLOW[True] == {"push": {"tags": ["v*"]}}  # PyYAML reads `on` as True


def test_a_publish_is_never_cancelled_by_another():
    assert WORKFLOW["concurrency"] == {
        "group": "publish-${{ github.ref }}",
        "cancel-in-progress": False,
    }


def uses():
    return [step["uses"] for job in JOBS.values() for step in job["steps"] if "uses" in step]


def test_every_action_is_pinned_to_a_commit():
    assert uses()
    for action in uses():
        assert re.search(r"@[0-9a-f]{40}$", action), action
    pinned = re.findall(r"uses: \S+@[0-9a-f]{40} # v\d+\.\d+\.\d+$", WORKFLOW_TEXT, re.M)
    assert len(pinned) == len(uses())


def test_the_shared_actions_carry_the_versions_table_pins():
    from vecten_shared.versions import VERSIONS

    for pin in (VERSIONS.github_actions["checkout"], VERSIONS.github_actions["setup_uv"]):
        assert f"uses: {pin}\n" in WORKFLOW_TEXT


def test_no_job_reads_a_repository_secret_but_the_token():
    assert WORKFLOW_TEXT.count("secrets") == WORKFLOW_TEXT.count("secrets.GITHUB_TOKEN") == 3
    readers = [name for name, job in JOBS.items() if "secrets.GITHUB_TOKEN" in str(job["steps"])]
    assert readers == ["images", "attest-images", "release-page"]


def runs():
    return [step["run"] for job in JOBS.values() for step in job["steps"] if "run" in step]


def test_no_run_line_interpolates_an_expression():
    assert runs()
    for script in runs():
        assert "${{" not in script, script


def test_packages_publish_by_trusted_publishing_only():
    (publish,) = [s for s in runs() if "uv publish" in s]
    assert "--trusted-publishing always" in publish
    assert '--publish-url "$INDEX_URL"' in publish
    assert '--check-url "$CHECK_URL"' in publish
    assert not re.search(r"--token|--password|--username|\s-[tpu]\s", publish)
    assert not re.search(r"UV_PUBLISH_(TOKEN|PASSWORD|USERNAME)", WORKFLOW_TEXT)


def test_every_job_after_target_waits_for_it():
    assert "needs" not in JOBS["target"]
    for name, job in JOBS.items():
        if name != "target":
            assert "target" in job["needs"], name
    assert {"packages", "images"} <= set(JOBS["verify"]["needs"])
    assert "packages" in JOBS["images"]["needs"]


def test_the_target_job_refuses_through_the_script():
    steps = JOBS["target"]["steps"]
    assert steps[0]["with"]["fetch-depth"] == 0
    (step,) = [s for s in steps if "publish_target.py" in s.get("run", "")]
    assert step["env"]["TAG"] == "${{ github.ref_name }}"
    assert 'publish_target.py "$TAG"' in step["run"]
    assert set(JOBS["target"]["outputs"]) == {
        "target",
        "index_url",
        "check_url",
        "version",
        *IMAGE_ARGS,
    }
    for name, value in JOBS["target"]["outputs"].items():
        assert value == f"${{{{ steps.target.outputs.{name} }}}}"


# Each image build argument the target job computes: its output name, and the argument's.
IMAGE_ARGS = {
    "airflow_image": "AIRFLOW_IMAGE",
    "airflow_version": "AIRFLOW_VERSION",
    "mcp_base_image": "BASE_IMAGE",
}
VERSIONS_TABLE = REPO / "packages/vecten-shared/src/vecten_shared/versions.toml"


def test_the_target_scripts_image_arguments_are_the_versions_tables():
    from vecten_shared.versions import VERSIONS

    assert publish_target().image_args(tomllib.loads(VERSIONS_TABLE.read_text())) == {
        "airflow_image": VERSIONS.airflow_image,
        "airflow_version": VERSIONS.airflow_version,
        "mcp_base_image": VERSIONS.mcp_base_image,
    }


def test_only_the_packages_run_in_the_target_environment():
    assert JOBS["packages"]["environment"] == "${{ needs.target.outputs.target }}"
    for name in PUBLISHING:
        job = JOBS[name]
        assert "candidate" in job["if"] and "release" in job["if"], name
    # One approval of a release: the images run once the approved packages job has succeeded.
    assert "packages" in JOBS["images"]["needs"]
    for name in JOBS.keys() - {"packages"}:
        assert "environment" not in JOBS[name], name


RULESETS = REPO / ".github/rulesets"


def ruleset(name):
    return json.loads((RULESETS / name).read_text())


def test_release_tags_are_created_moved_and_deleted_by_the_maintainers_only():
    rules = ruleset("release-tags.json")
    assert rules["target"] == "tag" and rules["enforcement"] == "active"
    assert rules["conditions"]["ref_name"] == {
        "include": ["refs/tags/v*"],
        "exclude": ["refs/tags/v*rc*"],
    }
    assert sorted(rule["type"] for rule in rules["rules"]) == ["creation", "deletion", "update"]
    assert rules["bypass_actors"] == [
        {"actor_id": 5, "actor_type": "RepositoryRole", "bypass_mode": "always"}
    ]


def test_candidate_tags_once_pushed_stay_where_they_are():
    rules = ruleset("candidate-tags.json")
    assert rules["target"] == "tag" and rules["enforcement"] == "active"
    assert rules["conditions"]["ref_name"] == {"include": ["refs/tags/v*rc*"], "exclude": []}
    assert sorted(rule["type"] for rule in rules["rules"]) == ["deletion", "update"]
    assert rules["bypass_actors"] == []


def test_only_the_publishing_jobs_hold_write_permissions():
    assert WORKFLOW["permissions"] == {"contents": "read"}
    assert JOBS["packages"]["permissions"] == {
        "contents": "read",
        "id-token": "write",
        "attestations": "write",
    }
    # The job that runs the tree's Dockerfiles holds no OIDC token: one escaping BuildKit could
    # otherwise sign provenance for any subject as this workflow.
    assert JOBS["images"]["permissions"] == {"contents": "read", "packages": "write"}
    assert JOBS["attest-images"]["permissions"] == {
        "packages": "write",
        "id-token": "write",
        "attestations": "write",
    }
    assert JOBS["release-page"]["permissions"] == {"contents": "write"}
    for name in JOBS.keys() - PUBLISHING - {"release-page"}:
        assert "write" not in str(JOBS[name].get("permissions", {})), name
    writers = [n for n, j in JOBS.items() if j.get("permissions", {}).get("packages") == "write"]
    assert writers == ["images", "attest-images"]


def build_pushes():
    steps = JOBS["images"]["steps"]
    return [s for s in steps if s.get("uses", "").startswith("docker/build-push-action@")]


def build_args(step):
    return dict(line.split("=", 1) for line in step["with"]["build-args"].splitlines())


REF_VERSION = "${{ steps.version.outputs.version }}"


def test_images_are_pushed_to_the_published_registry_under_the_refs_version():
    from vecten.stack.images import REQUIRED_PLATFORMS
    from vecten.stack.up import PUBLISHED_REGISTRY

    airflow, mcp = build_pushes()
    for step, name in ((airflow, "vecten-airflow"), (mcp, "vecten-mcp")):
        assert step["with"]["tags"] == f"{PUBLISHED_REGISTRY}/{name}:{REF_VERSION}"
        assert step["with"]["push"] is True
        assert step["with"]["context"] == "."
        assert step["with"]["platforms"] == ",".join(REQUIRED_PLATFORMS)
        assert build_args(step)["VECTEN_VERSION"] == REF_VERSION
    assert airflow["with"]["file"] == "images/airflow/Dockerfile"
    assert mcp["with"]["file"] == "images/mcp/Dockerfile"


# The SBOM generator runs beside the registry credential, and a tag can be moved, so the
# generator is named by digest.
SBOM_ATTEST = re.compile(
    r"type=sbom,generator=docker/buildkit-syft-scanner:\d+\.\d+\.\d+@sha256:[0-9a-f]{64}"
)


def test_a_build_push_takes_no_input_beyond_the_image_it_builds():
    for step in build_pushes():
        assert set(step["with"]) == {
            "context",
            "file",
            "platforms",
            "push",
            "tags",
            "build-args",
            "provenance",
            "attests",
        }
        assert step["with"]["provenance"] == "mode=max"
        assert SBOM_ATTEST.fullmatch(step["with"]["attests"]), step["with"]["attests"]
    assert len({step["with"]["attests"] for step in build_pushes()}) == 1


def test_the_build_arguments_are_those_build_images_passes(invoke):
    result = invoke("dev", "build-images", "--print", "--json", "--repo", str(REPO))
    assert result.exit_code == 0, result.stdout
    _, *commands = json.loads(result.stdout)["commands"]
    computed = publish_target().image_args(tomllib.loads(VERSIONS_TABLE.read_text()))
    for command, step in zip(commands, build_pushes(), strict=True):
        assert command[command.index("-f") + 1] == str(REPO / step["with"]["file"])
        passed = dict(
            command[i + 1].split("=", 1) for i, arg in enumerate(command) if arg == "--build-arg"
        )
        args = build_args(step)
        assert args.keys() == passed.keys()
        for name, value in args.items():
            if name == "VECTEN_VERSION":
                continue
            (output,) = [o for o, arg in IMAGE_ARGS.items() if arg == name]
            assert value == f"${{{{ needs.target.outputs.{output} }}}}"
            assert computed[output] == passed[name]


ATTEST = "actions/attest-build-provenance@4d101475d8b20a2381f78447822ac1eab6504dd8"


# The job that can push images runs these actions, by these commits, and no other step but the
# shell steps below; a change to either is a change to what holds the registry credential.
IMAGE_JOB_ACTIONS = [
    "actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1",
    "actions/download-artifact@9000827ccba6bdab643e8b6fd33ac0654aef8333",
    None,
    "docker/setup-qemu-action@99012661954931238ded8c8b007157a8430204e1",
    "docker/setup-buildx-action@f87e5991a6d7451dcb8d9637bfbc97413f497069",
    "docker/login-action@8aa5831fb8d48d8f76594c7ddde61ae58019f550",
    None,
    "docker/build-push-action@c3c9e263c25d99ce0380d002d59b67737d91b0dc",
    None,
    "docker/build-push-action@c3c9e263c25d99ce0380d002d59b67737d91b0dc",
]
# The job that signs the images' provenance holds the OIDC token and the registry credential, and
# runs these actions only: no checkout, no shell, nothing from the tagged tree.
ATTEST_JOB_ACTIONS = [
    "docker/login-action@8aa5831fb8d48d8f76594c7ddde61ae58019f550",
    ATTEST,
    ATTEST,
]
IMAGE_JOB_SHELL = """\
pattern='^v[0-9]+\\.[0-9]+\\.[0-9]+(rc[0-9]+)?$'
if ! [[ $REF_NAME =~ $pattern ]]; then
  echo "refused: the ref $REF_NAME is not vX.Y.Z or vX.Y.ZrcN" >&2
  exit 1
fi
echo "version=${REF_NAME#v}" >> "$GITHUB_OUTPUT"
"""
EXISTS_SHELL = """\
if output=$(docker buildx imagetools inspect "$REF" 2>&1); then
  digest=$(sed -n 's/^Digest: *//p' <<< "$output")
  if ! [[ $digest =~ ^sha256:[0-9a-f]{64}$ ]]; then
    echo "refused: inspecting $REF named no digest: $output" >&2
    exit 1
  fi
  echo "$REF exists as $digest; it is not pushed again"
  echo "exists=true" >> "$GITHUB_OUTPUT"
  echo "digest=$digest" >> "$GITHUB_OUTPUT"
elif [[ $output == *"$REF: not found"* ]]; then
  echo "$REF does not exist; building and pushing it"
  echo "exists=false" >> "$GITHUB_OUTPUT"
else
  echo "refused: inspecting $REF failed: $output" >&2
  exit 1
fi
"""


def image_ref(name):
    from vecten.stack.up import PUBLISHED_REGISTRY

    return f"{PUBLISHED_REGISTRY}/{name}:{REF_VERSION}"


def test_the_image_job_runs_only_its_pinned_actions_and_its_own_shell():
    steps = JOBS["images"]["steps"]
    assert [s.get("uses") for s in steps] == IMAGE_JOB_ACTIONS
    assert [s for s in steps if "uses" not in s] == [
        {
            "id": "version",
            "shell": "bash",
            "env": {"REF_NAME": "${{ github.ref_name }}"},
            "run": IMAGE_JOB_SHELL,
        },
        {
            "id": "airflow_exists",
            "shell": "bash",
            "env": {"REF": image_ref("vecten-airflow")},
            "run": EXISTS_SHELL,
        },
        {
            "id": "mcp_exists",
            "shell": "bash",
            "env": {"REF": image_ref("vecten-mcp")},
            "run": EXISTS_SHELL,
        },
    ]
    for step in steps:
        if "uses" in step:
            assert "run" not in step


def test_each_image_is_pushed_only_when_its_own_check_found_no_tag():
    steps = JOBS["images"]["steps"]
    airflow, mcp = build_pushes()
    for push, check in ((airflow, "airflow_exists"), (mcp, "mcp_exists")):
        assert push["if"] == f"steps.{check}.outputs.exists == 'false'"
        (step,) = [s for s in steps if s.get("id") == check]
        assert steps.index(step) == steps.index(push) - 1
        assert step["env"]["REF"] == push["with"]["tags"]
    assert steps.index(airflow) < steps.index(mcp)
    assert airflow["with"]["file"] == "images/airflow/Dockerfile"
    # Every other step runs under the implicit success(): a failed airflow build stops the job.
    for step in steps:
        assert "continue-on-error" not in step, step
        assert "if" not in step or step in (airflow, mcp), step


FAKE_DOCKER = """\
#!/bin/sh
printf '%s\\n' "$*" > "$FAKE_ARGS"
printf '%s\\n' "$FAKE_OUTPUT" >&2
exit "$FAKE_STATUS"
"""
AIRFLOW_REF = "ghcr.io/vecten/vecten-airflow:0.1.2"


def run_exists_step(tmp_path, status, message):
    (step,) = [s for s in JOBS["images"]["steps"] if s.get("id") == "airflow_exists"]
    script = tmp_path / "exists.sh"
    script.write_text(step["run"])
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    docker = bin_dir / "docker"
    docker.write_text(FAKE_DOCKER)
    docker.chmod(0o755)
    output = tmp_path / "github_output"
    output.write_text("")
    args = tmp_path / "args"
    env = {
        "PATH": f"{bin_dir}:{os.environ['PATH']}",
        "GITHUB_OUTPUT": str(output),
        "REF": AIRFLOW_REF,
        "FAKE_ARGS": str(args),
        "FAKE_OUTPUT": message,
        "FAKE_STATUS": str(status),
    }
    result = subprocess.run(
        ["bash", "--noprofile", "--norc", "-eo", "pipefail", str(script)],
        env=env,
        capture_output=True,
        text=True,
    )
    assert args.read_text() == f"buildx imagetools inspect {AIRFLOW_REF}\n"
    return result, output.read_text()


DIGEST = "sha256:" + "ab" * 32
INSPECTED = (
    f"Name:      {AIRFLOW_REF}\n"
    "MediaType: application/vnd.oci.image.index.v1+json\n"
    f"Digest:    {DIGEST}"
)


def test_an_existing_tag_is_not_pushed_again_and_hands_on_its_digest(tmp_path):
    result, output = run_exists_step(tmp_path, 0, INSPECTED)
    assert result.returncode == 0, result.stderr
    assert output == f"exists=true\ndigest={DIGEST}\n"


def test_an_existing_tag_whose_digest_cannot_be_read_stops_the_job(tmp_path):
    result, output = run_exists_step(tmp_path, 0, "Name: " + AIRFLOW_REF)
    assert result.returncode != 0
    assert output == ""
    assert "refused" in result.stderr


def test_a_tag_the_registry_does_not_hold_is_pushed(tmp_path):
    result, output = run_exists_step(tmp_path, 1, f"ERROR: {AIRFLOW_REF}: not found")
    assert result.returncode == 0, result.stderr
    assert output == "exists=false\n"


@pytest.mark.parametrize(
    "message",
    [
        "ERROR: failed to authorize: 401 Unauthorized",
        "ERROR: dial tcp: lookup ghcr.io: no such host",
        "ERROR: ghcr.io/vecten/vecten-mcp:0.1.2: not found",  # another ref than the one asked
        "ERROR: MANIFEST_UNKNOWN: manifest unknown",  # not tied to the ref asked
    ],
)
def test_a_registry_that_cannot_answer_is_never_read_as_absent(tmp_path, message):
    result, output = run_exists_step(tmp_path, 1, message)
    assert result.returncode != 0
    assert output == ""
    assert "refused" in result.stderr and message in result.stderr


def test_no_job_or_step_runs_the_tree_s_image_guard():
    assert "published" not in JOBS
    assert "published_images.py" not in WORKFLOW_TEXT
    assert not (REPO / "scripts/published_images.py").exists()


def test_the_image_job_leaves_no_token_in_the_build_context():
    (checkout,) = [s for s in JOBS["images"]["steps"] if "actions/checkout@" in s.get("uses", "")]
    assert checkout["with"] == {"persist-credentials": False}


def test_the_images_are_built_from_the_wheels_the_packages_job_published():
    (build,) = [s["run"] for s in JOBS["packages"]["steps"] if "uv build" in s.get("run", "")]
    assert "--sdist" not in build and "--out-dir dist" in build
    (upload,) = [s for s in JOBS["packages"]["steps"] if "upload-artifact@" in s.get("uses", "")]
    (download,) = [s for s in JOBS["images"]["steps"] if "download-artifact@" in s.get("uses", "")]
    assert upload["with"]["path"] == "dist/"
    assert download["with"] == {"name": upload["with"]["name"], "path": "dist"}
    for image in ("airflow", "mcp"):
        dockerfile = (REPO / f"images/{image}/Dockerfile").read_text()
        assert "source=dist,target=/mnt/wheels" in dockerfile


def version_step():
    (step,) = [s for s in JOBS["images"]["steps"] if s.get("id") == "version"]
    return step


def run_version_step(tmp_path, ref_name):
    script = tmp_path / "version.sh"
    script.write_text(version_step()["run"])
    output = tmp_path / "github_output"
    output.write_text("")
    env = {"PATH": os.environ["PATH"], "GITHUB_OUTPUT": str(output), "REF_NAME": ref_name}
    # The runner's command line for `shell: bash`.
    result = subprocess.run(
        ["bash", "--noprofile", "--norc", "-eo", "pipefail", str(script)],
        env=env,
        capture_output=True,
        text=True,
    )
    return result, output.read_text()


def test_the_image_version_comes_from_the_pushed_ref_through_env():
    step = version_step()
    assert step["env"] == {"REF_NAME": "${{ github.ref_name }}"}
    assert "$GITHUB_OUTPUT" in step["run"]


@pytest.mark.parametrize("ref_name, version", [("v0.1.2rc1", "0.1.2rc1"), ("v0.1.2", "0.1.2")])
def test_the_version_step_drops_the_v(tmp_path, ref_name, version):
    result, output = run_version_step(tmp_path, ref_name)
    assert result.returncode == 0, result.stderr
    assert output == f"version={version}\n"


@pytest.mark.parametrize(
    "ref_name",
    ["0.1.2", "vfoo", "", "v", "v0.1.2.dev1", "v0.1.2\nversion=0.1.1", "v0.1.2rc1-x"],
)
def test_the_version_step_refuses_any_other_ref(tmp_path, ref_name):
    result, output = run_version_step(tmp_path, ref_name)
    assert result.returncode != 0
    assert output == ""
    assert "refused" in result.stderr


def test_verify_checks_both_images_with_the_published_cli():
    steps = JOBS["verify"]["steps"]
    (check,) = [s for s in steps if "check-images" in s.get("run", "")]
    assert check["env"] == {"VERSION": "${{ needs.target.outputs.version }}"}
    assert check["run"].strip() == (
        '"$RUNNER_TEMP/published/bin/vecten" dev check-images --version "$VERSION"'
    )
    (install,) = [s for s in steps if "uv pip install" in s.get("run", "")]
    assert steps.index(install) < steps.index(check)


def test_verify_runs_only_after_the_images_job_succeeded():
    verify = JOBS["verify"]
    assert set(verify["needs"]) == {"target", "packages", "images", "attest-images"}
    assert "if" not in verify


def test_verify_installs_every_package_at_the_version():
    verify = "\n".join(s.get("run", "") for s in JOBS["verify"]["steps"])
    for name in ("vecten", "vecten-shared", "vecten-platform", "vecten-mcp"):
        assert f'"{name}==$VERSION"' in verify, name
    assert '[ "$("$venv/bin/vecten" version)" = "vecten $VERSION" ]' in verify
    assert '[ "$built" = "$published" ]' in verify


def test_publishing_jobs_restore_no_cache():
    for name in PUBLISHING:
        for step in JOBS[name]["steps"]:
            if step.get("uses", "").startswith("astral-sh/setup-uv@"):
                assert step["with"]["enable-cache"] is False, name
            assert "actions/cache" not in step.get("uses", ""), name


def test_the_images_job_runs_for_a_candidate_or_a_release():
    assert JOBS["images"]["needs"] == ["target", "packages"]
    assert JOBS["images"]["if"] == JOBS["packages"]["if"]


def test_verify_waits_for_each_published_hash():
    (compare,) = [s["run"] for s in JOBS["verify"]["steps"] if "sha256sum" in s.get("run", "")]
    assert "deadline=$((SECONDS + 300))" in compare
    assert '&& [ -n "$published" ]; do' in compare


def test_a_release_s_notes_are_rendered_before_anything_is_published():
    steps = JOBS["target"]["steps"]
    (target,) = [s for s in steps if s.get("id") == "target"]
    (render,) = [s for s in steps if "release_notes.py" in s.get("run", "")]
    (upload,) = [s for s in steps if s.get("uses", "").startswith("actions/upload-artifact@")]
    assert steps.index(target) < steps.index(render) < steps.index(upload)
    for step in (render, upload):
        assert step["if"] == "steps.target.outputs.target == 'release'"
    assert render["env"] == {"VERSION": "${{ steps.target.outputs.version }}"}
    assert render["run"].strip() == (
        'python3 scripts/release_notes.py "$VERSION" > "$RUNNER_TEMP/release-notes.md"'
    )
    assert upload["with"]["name"] == "release-notes"
    assert upload["with"]["path"] == "${{ runner.temp }}/release-notes.md"
    assert upload["with"]["if-no-files-found"] == "error"


def test_the_release_page_is_made_for_a_release_once_verify_succeeded():
    job = JOBS["release-page"]
    assert job["needs"] == ["target", "verify"]
    assert job["if"] == "needs.target.outputs.target == 'release'"


def test_the_release_page_job_runs_nothing_from_the_tagged_tree():
    steps = JOBS["release-page"]["steps"]
    actions = [s["uses"].split("@")[0] for s in steps if "uses" in s]
    assert actions == ["actions/download-artifact"]
    assert steps[0]["with"] == {"name": "release-notes", "path": "notes"}
    (script,) = [s["run"] for s in steps if "run" in s]
    for command in ("python", "uv ", "scripts/", "git "):
        assert command not in script, command


def release_page_step():
    (step,) = [s for s in JOBS["release-page"]["steps"] if "run" in s]
    return step


# Mimics gh: `api graphql --jq` prints the draft flag, nothing for no Release, and exits
# non-zero on an error; every call is recorded, the lookup by the fields it names.
FAKE_GH = """\
#!/bin/sh
if [ "$1" = api ]; then
  fields=""
  for arg in "$@"; do
    case $arg in owner=*|name=*|tag=*) fields="$fields $arg" ;; esac
  done
  printf '%s %s%s\\n' "$1" "$2" "$fields" >> "$FAKE_ARGS"
  if [ "$FAKE_STATUS" != 0 ]; then
    printf '%s\\n' "$FAKE_OUTPUT" >&2
    exit "$FAKE_STATUS"
  fi
  [ -z "$FAKE_OUTPUT" ] || printf '%s\\n' "$FAKE_OUTPUT"
  exit 0
fi
printf '%s\\n' "$*" >> "$FAKE_ARGS"
"""
LOOKUP = "api graphql owner=vecten name=vecten-open tag=v0.1.2"


def run_release_page_step(tmp_path, status, output):
    step = release_page_step()
    assert step["env"] == {
        "GH_TOKEN": "${{ secrets.GITHUB_TOKEN }}",
        "GH_REPO": "${{ github.repository }}",
        "TAG": "${{ github.ref_name }}",
        "VERSION": "${{ needs.target.outputs.version }}",
    }
    script = tmp_path / "release-page.sh"
    script.write_text(step["run"])
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    gh = bin_dir / "gh"
    gh.write_text(FAKE_GH)
    gh.chmod(0o755)
    args = tmp_path / "args"
    args.write_text("")
    env = {
        "PATH": f"{bin_dir}:{os.environ['PATH']}",
        "GH_REPO": "vecten/vecten-open",
        "TAG": "v0.1.2",
        "VERSION": "0.1.2",
        "FAKE_ARGS": str(args),
        "FAKE_OUTPUT": output,
        "FAKE_STATUS": str(status),
    }
    result = subprocess.run(
        ["bash", "--noprofile", "--norc", "-eo", "pipefail", str(script)],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
    )
    return result, args.read_text().splitlines()


def test_the_lookup_asks_for_the_release_s_draft_flag_in_one_query():
    script = release_page_step()["run"]
    assert "release(tagName: $tag) { isDraft }" in script
    assert "--jq '.data.repository.release.isDraft'" in script
    assert "gh release view" not in script


def test_a_missing_release_page_is_created_from_the_rendered_notes(tmp_path):
    result, calls = run_release_page_step(tmp_path, 0, "")
    assert result.returncode == 0, result.stderr
    assert calls == [
        LOOKUP,
        "release create v0.1.2 --verify-tag --title Vecten Open 0.1.2"
        " --notes-file notes/release-notes.md",
    ]


def test_a_published_release_page_is_left_as_it_is(tmp_path):
    result, calls = run_release_page_step(tmp_path, 0, "false")
    assert result.returncode == 0, result.stderr
    assert calls == [LOOKUP]


def test_a_draft_release_page_stops_the_job_for_the_maintainer_to_publish(tmp_path):
    result, calls = run_release_page_step(tmp_path, 0, "true")
    assert result.returncode != 0
    assert calls == [LOOKUP]
    assert "refused" in result.stderr and "draft" in result.stderr


@pytest.mark.parametrize(
    "status, output",
    [
        (1, "HTTP 401: Bad credentials (https://api.github.com/graphql)"),
        (1, "gh: Could not resolve to a Repository with the name 'vecten/vecten-open'."),
        (1, "error connecting to api.github.com"),
        (0, "unexpected"),
    ],
)
def test_a_lookup_that_cannot_answer_is_never_read_as_absent(tmp_path, status, output):
    result, calls = run_release_page_step(tmp_path, status, output)
    assert result.returncode != 0
    assert calls == [LOOKUP]
    assert output in result.stderr


def attestations(job):
    return [s for s in JOBS[job]["steps"] if s.get("uses", "").startswith(ATTEST)]


def test_the_wheels_are_attested_before_they_are_published():
    steps = JOBS["packages"]["steps"]
    (attest,) = attestations("packages")
    assert attest["with"] == {"subject-path": "dist/*"}
    names = [s.get("uses", s.get("run", "")) for s in steps]
    build = next(i for i, n in enumerate(names) if n.startswith("uv build"))
    publish = next(i for i, n in enumerate(names) if "uv publish" in n)
    assert build < steps.index(attest) < publish


def test_the_images_job_hands_on_each_image_s_digest_built_or_found():
    outputs = JOBS["images"]["outputs"]
    airflow, mcp = build_pushes()
    for build, check, name in ((airflow, "airflow_exists", "airflow"), (mcp, "mcp_exists", "mcp")):
        assert outputs[f"{name}_digest"] == (
            f"${{{{ steps.{build['id']}.outputs.digest || steps.{check}.outputs.digest }}}}"
        )


def test_every_image_is_attested_in_a_job_of_its_own_built_now_or_before():
    from vecten.stack.up import PUBLISHED_REGISTRY

    job = JOBS["attest-images"]
    assert job["needs"] == ["target", "images"]
    assert job["if"] == JOBS["images"]["if"]
    assert [s.get("uses") for s in job["steps"]] == ATTEST_JOB_ACTIONS
    attests = attestations("attest-images")
    for attest, name in zip(attests, ("airflow", "mcp"), strict=True):
        # No `if`: a rerun attests an image an earlier attempt pushed, and attesting twice is
        # harmless.
        assert "if" not in attest
        assert attest["with"] == {
            "subject-name": f"{PUBLISHED_REGISTRY}/vecten-{name}",
            "subject-digest": f"${{{{ needs.images.outputs.{name}_digest }}}}",
            "push-to-registry": True,
            "create-storage-record": False,
        }
