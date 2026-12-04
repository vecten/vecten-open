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
