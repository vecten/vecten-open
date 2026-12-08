"""scripts/live/sandbox_project.py: point a sandbox project at a candidate, check it before push."""

import importlib.util
import os
import subprocess
import sys
from pathlib import Path

import pytest

from vecten.scaffold.render import render_project
from vecten_shared.versions import VERSIONS

from .scaffold_matrix import MATRIX

REPO = Path(__file__).resolve().parents[3]
SCRIPT = REPO / "scripts/live/sandbox_project.py"
CANDIDATE = VERSIONS.vecten
SECRET = "correct-horse-battery-staple-9"


def mod():
    spec = importlib.util.spec_from_file_location("sandbox_project", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def deployed(cloud):
    return next(
        p
        for p in MATRIX
        if p.cloud == cloud
        and p.render_deploy
        and not p.has_warehouse
        and p.profile == "standard"
        and p.components == ["platform", "mcp"]
    )


@pytest.fixture(scope="module", params=["aws", "scaleway"])
def rendered(request, tmp_path_factory):
    target = tmp_path_factory.mktemp("sandbox") / "proj"
    render_project(target, deployed(request.param))
    workflows = target / ".github" / "workflows"
    return {p.name: p.read_bytes().decode() for p in sorted(workflows.iterdir())}


# The secret check lists files under the macOS sandbox, which cannot start inside another
# sandbox; the tests run its off-macOS form, which is otherwise the same.
ACCESS_OFF_MACOS = f"""
import importlib.util, sys
spec = importlib.util.spec_from_file_location("access", {str(SCRIPT.with_name("access.py"))!r})
access = importlib.util.module_from_spec(spec)
spec.loader.exec_module(access)
access.PLATFORM = "linux"
sys.exit(access.main(sys.argv[1:]))
"""
RUNNER = f"""
import importlib.util, sys
spec = importlib.util.spec_from_file_location("sandbox_project", {str(SCRIPT)!r})
project = importlib.util.module_from_spec(spec)
spec.loader.exec_module(project)
project.ACCESS = sys.argv[1]
sys.exit(project.main(sys.argv[2:]))
"""


@pytest.fixture(scope="module")
def access_off_macos(tmp_path_factory):
    path = tmp_path_factory.mktemp("access") / "access_off_macos.py"
    path.write_text(ACCESS_OFF_MACOS)
    return path


@pytest.fixture
def run(access_off_macos):
    def run(*args, home=None):
        env = {key: value for key, value in os.environ.items() if key != "VECTEN_LIVE_SECRET_HITS"}
        if home:
            env["VECTEN_LIVE_HOME"] = str(home)
        command = [sys.executable, "-c", RUNNER, str(access_off_macos), *map(str, args)]
        return subprocess.run(command, capture_output=True, text=True, env=env)

    return run


def git(root, *args):
    subprocess.run(["git", *args], cwd=root, check=True, capture_output=True)


def project(tmp_path, files):
    root = tmp_path / "project"
    root.mkdir()
    git(root, "init", "-q")
    for name, text in files.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(text)
    if files:
        git(root, "add", *files)
    return root


def credential_home(tmp_path):
    home = tmp_path / "home"
    (home / "aws").mkdir(parents=True)
    (home / "aws/credentials").write_text(f"[livecheck]\naws_secret_access_key = {SECRET}\n")
    return home


def stand_in(tmp_path, body):
    path = tmp_path / "stand_in.py"
    path.write_text(body)
    module = mod()
    module.ACCESS = path
    return module


def test_every_install_line_of_every_rendered_workflow_is_patched(rendered):
    sp = mod()
    seen = 0
    for text in rendered.values():
        for line in sp.patch(text, CANDIDATE).splitlines():
            if "vecten==" in line:
                seen += 1
                for package in sp.PACKAGES:
                    assert f"--find-links https://test.pypi.org/simple/{package}/" in line
    assert seen >= 5


def test_options_follow_the_pin_for_uv_tool_and_follow_uvx_for_uvx(rendered):
    sp = mod()
    patched = "".join(sp.patch(t, CANDIDATE) for t in rendered.values())
    assert f'uv tool install "vecten=={CANDIDATE}" {sp.FIND_LINKS}\n' in patched
    assert f'uvx {sp.FIND_LINKS} --with "vecten=={CANDIDATE}" vecten mcp validate' in patched
    assert f'uv tool install "vecten==$VECTEN_VERSION" {sp.FIND_LINKS}\n' in patched


def test_patch_twice_is_patch_once(rendered):
    sp = mod()
    for text in rendered.values():
        once = sp.patch(text, CANDIDATE)
        assert sp.patch(once, CANDIDATE) == once


def test_unpatch_restores_the_rendered_text_byte_for_byte(rendered):
    sp = mod()
    for text in rendered.values():
        assert sp.unpatch(sp.patch(text, CANDIDATE)) == text
        assert sp.unpatch(text) == text


def test_unpatch_keeps_line_endings_and_trailing_whitespace():
    sp = mod()
    text = (
        'a\r\n  - run: uv tool install "vecten==1.2.3"  \r\n'
        '  - run: uvx --with "vecten==1.2.3"\t\r\n'
    )
    assert sp.unpatch(sp.patch(text, "1.2.3")) == text
    assert sp.patch(text, "1.2.3").count("\r\n") == 3


def test_a_workflow_without_a_pin_is_unchanged():
    sp = mod()
    text = "name: x\non: push\njobs: {}\n"
    assert sp.patch(text, "1.2.3") == text


def test_a_pin_for_another_version_is_refused():
    sp = mod()
    with pytest.raises(sp.Refused, match="1.2.2"):
        sp.patch('run: uv tool install "vecten==1.2.2"\n', "1.2.3")


def test_candidate_command_patches_every_workflow_and_release_restores_them(
    rendered, tmp_path, run
):
    workflows = tmp_path / ".github/workflows"
    workflows.mkdir(parents=True)
    for name, text in rendered.items():
        (workflows / name).write_bytes(text.encode())
    assert run("candidate", tmp_path, CANDIDATE).returncode == 0
    for name, text in rendered.items():
        assert (workflows / name).read_bytes().decode() == mod().patch(text, CANDIDATE)
    assert run("release", tmp_path).returncode == 0
    for name, text in rendered.items():
        assert (workflows / name).read_bytes().decode() == text


def test_candidate_command_names_file_and_version_and_changes_nothing_on_a_mismatch(tmp_path, run):
    workflows = tmp_path / ".github/workflows"
    workflows.mkdir(parents=True)
    good = 'run: uv tool install "vecten==1.2.3"\n'
    (workflows / "a.yml").write_text(good)
    (workflows / "b.yml").write_text('run: uv tool install "vecten==1.0.0"\n')
    result = run("candidate", tmp_path, "1.2.3")
    assert result.returncode == 3
    assert "b.yml" in result.stderr and "1.0.0" in result.stderr
    assert (workflows / "a.yml").read_text() == good


def test_candidate_command_refuses_a_project_with_no_workflows(tmp_path, run):
    assert run("candidate", tmp_path, "1.2.3").returncode == 3


def test_check_public_refuses_a_tracked_env_file(tmp_path, run):
    root = project(tmp_path, {".env": "A=1\n", "app/.env.local": "B=2\n", "README.md": "x\n"})
    result = run("check-public", root, home=credential_home(tmp_path))
    assert result.returncode == 1
    assert ".env" in result.stdout and "app/.env.local" in result.stdout
    assert "README.md" not in result.stdout


@pytest.mark.parametrize(
    "name",
    [
        "tls/server.pem",
        "tls/server.key",
        ".env.production",
        "tls/KEY.PEM",
        "TLS/Server.Key",
        ".ENV",
    ],
)
def test_check_public_refuses_key_and_pem_file_names(tmp_path, name, run):
    root = project(tmp_path, {name: "x\n"})
    result = run("check-public", root, home=credential_home(tmp_path))
    assert (result.returncode, name in result.stdout) == (1, True)


def certificate(name: str) -> str:
    """A real self-signed public certificate in PEM."""
    import datetime

    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import NameOID

    key = ec.generate_private_key(ec.SECP256R1())
    subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, name)])
    now = datetime.datetime.now(datetime.UTC)
    cert = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(subject)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now)
        .not_valid_after(now + datetime.timedelta(days=1))
        .sign(key, hashes.SHA256())
    )
    return cert.public_bytes(serialization.Encoding.PEM).decode()


CERT = certificate("ca one")
CERT_TWO = certificate("ca two")
TRUNCATED = "-----BEGIN CERTIFICATE-----\nMIIBszCCAVmgAwIBAgIUGtL7z\n-----END CERTIFICATE-----\n"
KEY = "-----BEGIN PRIVATE KEY-----\nMIIEvQIBADANBgkqhkiG9w0B\n-----END PRIVATE KEY-----\n"


def test_check_public_passes_a_warehouse_ca_of_certificates_only(tmp_path, run):
    root = project(tmp_path, {"deploy/warehouse-ca.pem": CERT + CERT_TWO, "README.md": "x\n"})
    git(root, "-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-qm", "ca")
    result = run("check-public", root, home=credential_home(tmp_path))
    assert (result.returncode, result.stdout) == (0, "")


@pytest.mark.parametrize("text", [CERT + KEY, CERT + TRUNCATED, TRUNCATED, "x\n", ""])
def test_check_public_refuses_a_warehouse_ca_holding_anything_but_certificates(tmp_path, run, text):
    root = project(tmp_path, {"deploy/warehouse-ca.pem": text})
    result = run("check-public", root, home=credential_home(tmp_path))
    assert (result.returncode, "deploy/warehouse-ca.pem" in result.stdout) == (1, True)


def test_check_public_refuses_a_warehouse_ca_that_held_a_key_in_a_commit(tmp_path, run):
    root = project(tmp_path, {"deploy/warehouse-ca.pem": CERT + KEY})
    git(root, "-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-qm", "key")
    (root / "deploy/warehouse-ca.pem").write_text(CERT)
    git(root, "add", "deploy/warehouse-ca.pem")
    result = run("check-public", root, home=credential_home(tmp_path))
    assert result.returncode == 1 and "in a commit" in result.stdout


def test_check_public_refuses_a_warehouse_ca_version_only_a_merged_branch_holds(tmp_path, run):
    """A deleted branch committed a key in the file and its merge kept main's version, so the
    merge matches its first parent and a path-limited log prunes the branch; a push still sends
    the key's commit."""
    who = ["-c", "user.name=t", "-c", "user.email=t@example.com"]
    root = project(tmp_path, {"deploy/warehouse-ca.pem": CERT})
    git(root, *who, "commit", "-qm", "ca")
    git(root, "switch", "-q", "-c", "side")
    (root / "deploy/warehouse-ca.pem").write_text(CERT + KEY)
    git(root, *who, "commit", "-qam", "side key")
    git(root, "switch", "-q", "-")
    git(root, *who, "merge", "-q", "-s", "ours", "side", "-m", "merge side")
    git(root, "branch", "-q", "-D", "side")
    result = run("check-public", root, home=credential_home(tmp_path))
    assert result.returncode == 1 and "deploy/warehouse-ca.pem" in result.stdout


def test_check_public_passes_certificates_only_at_the_warehouse_ca_path(tmp_path, run):
    root = project(tmp_path, {"tls/ca.pem": CERT, "deploy/other-ca.pem": CERT})
    result = run("check-public", root, home=credential_home(tmp_path))
    assert result.returncode == 1
    assert "tls/ca.pem" in result.stdout and "deploy/other-ca.pem" in result.stdout


def test_check_public_refuses_a_credential_value_in_a_tracked_file(tmp_path, run):
    root = project(tmp_path, {"infra/main.tf": f'x = "{SECRET}"\n', "README.md": "x\n"})
    result = run("check-public", root, home=credential_home(tmp_path))
    assert result.returncode == 1
    assert "infra/main.tf" in result.stdout and "README.md" not in result.stdout
    assert SECRET not in result.stdout + result.stderr


def test_check_public_lists_every_path_with_the_check_that_caught_it(tmp_path, run):
    root = project(tmp_path, {".env": f"K={SECRET}\n", "a.txt": SECRET})
    result = run("check-public", root, home=credential_home(tmp_path))
    lines = result.stdout.splitlines()
    assert result.returncode == 1
    assert any(x.startswith(".env") and "file name" in x for x in lines)
    assert any(x.startswith(".env") and "credential" in x for x in lines)
    assert any(x.startswith("a.txt") and "credential" in x for x in lines)


def test_check_public_passes_a_clean_project(tmp_path, run):
    root = project(tmp_path, {"README.md": "# Sandbox\n", "src/a.py": "x = 1\n"})
    result = run("check-public", root, home=credential_home(tmp_path))
    assert (result.returncode, result.stdout) == (0, "")


def test_check_public_is_not_clean_when_the_credential_home_is_missing(tmp_path, run):
    root = project(tmp_path, {"README.md": "# Sandbox\n"})
    result = run("check-public", root, home=tmp_path / "absent")
    assert result.returncode == 3
    assert "credential home" in result.stderr


def test_check_public_is_not_clean_when_the_secret_check_cannot_run(tmp_path):
    root = project(tmp_path, {"README.md": "x\n"})
    for body in ("import sys; sys.exit(2)", "raise SystemExit(7)"):
        assert stand_in(tmp_path, body).main(["check-public", str(root)]) == 3
    missing = mod()
    missing.ACCESS = tmp_path / "absent.py"
    assert missing.main(["check-public", str(root)]) == 3


def test_a_name_hit_still_exits_nonzero_when_the_secret_check_cannot_run(tmp_path):
    root = project(tmp_path, {".env": "A=1\n"})
    assert stand_in(tmp_path, "raise SystemExit(2)").main(["check-public", str(root)]) != 0


def test_check_public_relays_the_secret_check_message(tmp_path, capsys):
    root = project(tmp_path, {"README.md": "x\n"})
    body = "import sys; print('access: no credential home at X', file=sys.stderr); sys.exit(3)"
    assert stand_in(tmp_path, body).main(["check-public", str(root)]) == 3
    assert "no credential home at X" in capsys.readouterr().err


def test_check_public_refuses_a_non_repository_and_an_empty_index(tmp_path, run):
    home = credential_home(tmp_path)
    plain = tmp_path / "plain"
    plain.mkdir()
    assert run("check-public", plain, home=home).returncode == 3
    assert run("check-public", project(tmp_path, {}), home=home).returncode == 3


def test_a_forbidden_name_renamed_away_and_deleted_is_found_on_its_own(tmp_path, run):
    root = project(tmp_path, {"README.md": "x\n", "deploy.key": "a-project-credential\n"})
    identity = ["-c", "user.name=Test", "-c", "user.email=test@example.invalid"]
    identity += ["-c", "commit.gpgsign=false"]
    git(root, *identity, "commit", "-q", "-m", "key")
    git(root, "mv", "deploy.key", "deploy.key.bak")
    git(root, *identity, "commit", "-q", "-m", "rename the key")
    git(root, "rm", "-q", "deploy.key.bak")
    git(root, *identity, "commit", "-q", "-m", "remove the key")
    result = run("check-public", root, home=credential_home(tmp_path))
    rewrite = "removing the file is not enough: rewrite the history or render the project afresh"
    assert (result.returncode, result.stdout) == (
        1,
        f"deploy.key  (file name; in a commit: {rewrite})\n",
    ), result.stderr


def test_check_public_refuses_a_subdirectory_of_the_project(tmp_path, run):
    root = project(tmp_path, {"README.md": "x\n", "infra/main.tf": "x = 1\n"})
    result = run("check-public", root / "infra", home=credential_home(tmp_path))
    assert (result.returncode, result.stdout) == (3, "")
    assert f"top level of its work tree, {root.resolve()}" in result.stderr


@pytest.mark.parametrize(
    "body",
    [
        "import sys; print('Traceback', file=sys.stderr); sys.exit(1)",
        "print('Traceback (most recent call last):'); raise SystemExit(1)",
        "print('README.md'); raise SystemExit(0)",
    ],
)
def test_check_public_refuses_a_secret_check_that_cannot_be_read_as_a_verdict(tmp_path, body):
    root = project(tmp_path, {"README.md": "x\n"})
    assert stand_in(tmp_path, body).main(["check-public", str(root)]) == 3


def test_check_public_names_the_last_stderr_line_when_the_secret_check_crashes(tmp_path, capsys):
    root = project(tmp_path, {"README.md": "x\n"})
    body = "import sys; print('a\\nImportError: boom', file=sys.stderr); sys.exit(1)"
    assert stand_in(tmp_path, body).main(["check-public", str(root)]) == 3
    assert "without naming a path: ImportError: boom" in capsys.readouterr().err


@pytest.mark.parametrize(
    "line",
    [
        "run: uv tool install vecten==1.2.3",
        'run: uv tool install "vecten==${{ steps.v.outputs.version }}"',
        'run: uv tool install "vecten==1.2.3[extra]"',
        'run: pip install "vecten==1.2.3"',
    ],
)
def test_a_pin_the_patterns_cannot_patch_is_refused(line):
    sp = mod()
    with pytest.raises(sp.Refused):
        sp.patch(line + "\n", "1.2.3")


def test_only_the_version_variable_of_the_rendered_workflows_is_exempt_from_the_version_check():
    sp = mod()
    for ok in ("$VECTEN_VERSION", "${VECTEN_VERSION}"):
        sp.patch(f'run: uv tool install "vecten=={ok}"\n', "1.2.3")
    with pytest.raises(sp.Refused, match="OTHER"):
        sp.patch('run: uv tool install "vecten==$OTHER"\n', "1.2.3")


def test_a_workflow_link_that_leaves_the_project_is_refused_and_its_target_kept(tmp_path, run):
    workflows = tmp_path / "proj/.github/workflows"
    workflows.mkdir(parents=True)
    good = 'run: uv tool install "vecten==1.2.3"\n'
    (workflows / "a.yml").write_text(good)
    outside = tmp_path / "outside.yml"
    outside.write_text(good)
    (workflows / "b.yml").symlink_to(outside)
    for command in (["candidate", tmp_path / "proj", "1.2.3"], ["release", tmp_path / "proj"]):
        result = run(*command)
        assert result.returncode == 3
        assert "b.yml" in result.stderr and "outside the project" in result.stderr
        assert outside.read_text() == good
        assert (workflows / "a.yml").read_text() == good


def test_a_workflow_directory_that_leads_outside_the_project_is_refused(tmp_path, run):
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    (elsewhere / "a.yml").write_text('run: uv tool install "vecten==1.2.3"\n')
    (tmp_path / "proj/.github").mkdir(parents=True)
    (tmp_path / "proj/.github/workflows").symlink_to(elsewhere)
    result = run("candidate", tmp_path / "proj", "1.2.3")
    assert result.returncode == 3
    assert "outside the project" in result.stderr
    assert "find-links" not in (elsewhere / "a.yml").read_text()


def test_a_workflow_link_inside_the_project_is_skipped(tmp_path, run):
    workflows = tmp_path / "proj/.github/workflows"
    workflows.mkdir(parents=True)
    (workflows / "a.yml").write_text('run: uv tool install "vecten==1.2.3"\n')
    (workflows / "b.yml").symlink_to("a.yml")
    assert run("candidate", tmp_path / "proj", "1.2.3").returncode == 0
    assert (workflows / "a.yml").read_text().count("--find-links") == len(mod().PACKAGES)
    assert (workflows / "b.yml").is_symlink()


def handed(monkeypatch, value):
    monkeypatch.setenv("VECTEN_LIVE_SECRET_HITS", value)
    module = mod()
    module.ACCESS = Path("/nonexistent/access.py")
    return module


def test_check_public_takes_the_secret_check_the_wrapper_hands_over(tmp_path, monkeypatch, capsys):
    root = project(tmp_path, {"README.md": "x\n", "infra/main.tf": "y\n"})
    finding = '[{"path": "infra/main.tf", "found": ["working-tree", "staged"]}]'
    assert handed(monkeypatch, finding).main(["check-public", str(root)]) == 1
    expected = "infra/main.tf  (credential value; in the working tree, staged)\n"
    assert capsys.readouterr().out == expected
    assert handed(monkeypatch, "[]").main(["check-public", str(root)]) == 0


@pytest.mark.parametrize(
    "value",
    [
        '[{"path": "elsewhere.txt", "found": ["working-tree"]}]',
        '[{"path": "README.md", "found": ["somewhere"]}]',
        '[{"path": "README.md", "found": []}]',
        '["README.md"]',
        "not json",
        '{"a": 1}',
        "[1]",
    ],
)
def test_check_public_refuses_a_handed_secret_check_it_cannot_trust(tmp_path, monkeypatch, value):
    root = project(tmp_path, {"README.md": "x\n"})
    assert handed(monkeypatch, value).main(["check-public", str(root)]) == 3
