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


def test_a_missing_api_key_fails_the_settings_check_without_the_key_in_the_step():
    step = _step("the review settings are configured")
    assert step["env"]["HAS_OPENAI_API_KEY"] == "${{ secrets.OPENAI_API_KEY != '' }}"
    assert "OPENAI_API_KEY" in step["run"]
    assert not any("secrets." in value and "!=" not in value for value in step["env"].values())


def test_the_size_limit_counts_bytes():
    assert "CODEX_REVIEW_MAX_DIFF_LINES" not in yaml.safe_dump(WORKFLOW)
    assert REVIEW["env"]["CODEX_REVIEW_MAX_DIFF_BYTES"] == "${{ vars.CODEX_REVIEW_MAX_DIFF_BYTES }}"
    run = _step("Fetch the diff")["run"]
    assert "wc -c" in run
    assert "wc -l" not in run
