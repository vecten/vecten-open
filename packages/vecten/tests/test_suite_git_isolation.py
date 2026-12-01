import os
import subprocess
from pathlib import Path

GIT_TIMEOUT_SECONDS = 30


def run_git(repo: Path, env: dict[str, str], *args: str) -> str:
    return subprocess.run(
        ["git", *args],
        cwd=repo,
        env=env,
        check=True,
        capture_output=True,
        text=True,
        timeout=GIT_TIMEOUT_SECONDS,
    ).stdout


def test_git_in_the_suite_ignores_the_developers_default_ignore_and_attributes(tmp_path):
    # Git reads $XDG_CONFIG_HOME/git/ignore and attributes by default, with no config entry
    # naming them, so GIT_CONFIG_GLOBAL alone leaves them in force.
    xdg = tmp_path / "xdg"
    (xdg / "git").mkdir(parents=True)
    (xdg / "git" / "ignore").write_text("*.env\n")
    (xdg / "git" / "attributes").write_text("* filter=lfs\n")
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "a.env").write_text("A=1\n")
    env = os.environ | {"XDG_CONFIG_HOME": str(xdg), "HOME": str(tmp_path)}

    run_git(repo, env, "init", "--quiet")

    assert run_git(repo, env, "status", "--porcelain", "--ignored") == "?? a.env\n"
    assert run_git(repo, env, "check-attr", "filter", "a.env") == "a.env: filter: unspecified\n"
