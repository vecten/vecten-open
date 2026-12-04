from pathlib import Path

import yaml

REPO = Path(__file__).resolve().parents[3]
WORKFLOW = yaml.safe_load((REPO / ".github/workflows/codex-review.yml").read_text())
REVIEW = WORKFLOW["jobs"]["review"]


def _step(name_start):
    (step,) = [s for s in REVIEW["steps"] if s.get("name", "").startswith(name_start)]
    return step


def test_only_a_run_that_reviews_joins_the_cancelling_group():
    assert "concurrency" not in WORKFLOW
    assert REVIEW["concurrency"]["cancel-in-progress"] is True
    assert "concurrency" not in WORKFLOW["jobs"]["comment"]


def test_the_job_token_reaches_only_the_steps_that_call_gh():
    assert "GH_TOKEN" not in REVIEW["env"]
    with_token = [s["name"] for s in REVIEW["steps"] if "GH_TOKEN" in s.get("env", {})]
    assert with_token == [
        "Resolve the pull request's base branch",
        "Fetch the diff and hold it to the size limit",
    ]
    assert all("gh " in _step(name)["run"] for name in with_token)
