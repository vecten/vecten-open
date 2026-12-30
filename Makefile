# Thin wrappers over the commands CI runs (.github/workflows/ci.yml); the workflow stays the
# source of truth, so a step changed there is changed here too.

SHELL := bash
.DEFAULT_GOAL := help

UNIT_MARKERS := not docker and not network and not terraform and not browser and not snowflake_live
VERSIONS_TOML := packages/vecten-shared/src/vecten_shared/versions.toml
# Per checkout, by name and path, so worktrees running at once never clear each other's files.
CHECKOUT_ID := $(notdir $(CURDIR))-$(firstword $(shell printf '%s' '$(CURDIR)' | cksum))
SCRATCH_DIR := $(patsubst %/,%,$(or $(TMPDIR),/tmp))/vecten-$(CHECKOUT_ID)
WHEELS_DIR := $(SCRATCH_DIR)/wheels
PREFLIGHT_LOGS := $(SCRATCH_DIR)/preflight
# Parameters: set on the command line (make e2e TESTS=...); plain `=` keeps a same-named
# environment variable from changing a target unseen.
BASE =
MARKER = docker or network
TESTS =
SEED =
BROWSERS =
VERSION =
DATE =
DRY_RUN =
# The recipe names this, not MAKE itself: a recipe line naming MAKE runs even under make -n,
# so a dry run would start every step.
PREFLIGHT_MAKE := $(MAKE)

.PHONY: help setup sync base lint types format comments wheels versions test shuffle e2e terraform browser images plugin changelog preflight hooks

help: ## List the targets
	@grep -E '^[a-z0-9-]+:.*## ' $(MAKEFILE_LIST) | awk -F ':.*## ' '{printf "  %-10s %s\n", $$1, $$2}'

setup: ## One-time setup: packages, the pre-commit hook, a tool check (BROWSERS=1 adds Playwright's browsers)
	@uv run --no-project python scripts/check_tools.py
	uv sync --locked --all-packages --quiet
	$(if $(BROWSERS),uv run --group browser playwright install chromium webkit)
	@$(MAKE) --no-print-directory hooks

sync: ## Install every package and the dev group from the lock
	uv sync --locked --all-packages

base: ## Fail when the branch lacks commits of its base: BASE=<commit>, or the remote's open release branch (main for a hotfix); warns when it can't tell
	uv run --no-project python scripts/base_check.py $(if $(BASE),--base '$(BASE)')

lint: ## Ruff lint and format check of the working tree
	uv run ruff check .
	uv run ruff format --check .

types: ## Type check with ty
	uv run ty check

format: ## Apply ruff's fixes and formatting
	uv run ruff check --fix .
	uv run ruff format .

comments: ## Comment lint on committed HEAD since BASE=<commit> (default: merge base with the open release branch)
	uv run python scripts/comment_lint.py $(if $(BASE),--base '$(BASE)')

wheels: ## Extension contracts and edition boundary in the release wheels
	rm -rf '$(WHEELS_DIR)'
	uv build --all-packages --wheel --out-dir '$(WHEELS_DIR)'
	uv build packages/vecten/tests/fixtures/extension --wheel --out-dir '$(WHEELS_DIR)'
	uv run python scripts/check_extension_wheels.py '$(WHEELS_DIR)'

# set -euo pipefail in the recipe itself: macOS's make 3.81 ignores .SHELLFLAGS.
versions: ## Versions table agrees with the image build args
	set -euo pipefail; \
	expected=$$(uv run python -c "import tomllib;print(tomllib.load(open('$(VERSIONS_TOML)','rb'))['images']['airflow'])"); \
	tag=$${expected##*:}; version=$${tag%%-*}; \
	args=$$(uv run vecten dev build-images --print --json); \
	grep -qF "AIRFLOW_IMAGE=$${expected}\"" <<<"$$args"; \
	grep -qF "AIRFLOW_VERSION=$${version}\"" <<<"$$args"

test: ## Unit tests of the working tree (no services needed)
	uv run pytest -m "$(UNIT_MARKERS)" -q -n auto --dist loadgroup --cov --cov-report=term:skip-covered

shuffle: ## Unit tests in random order (SEED=<n> replays the order a run printed)
	uv run pytest -m "$(UNIT_MARKERS)" -q -n auto --dist loadgroup -p randomly $(if $(SEED),--randomly-seed='$(SEED)')

e2e: ## Docker and network tests (make e2e TESTS=<paths> MARKER=docker)
	uv run pytest -m "$(MARKER)" -q -x --timeout 2400 --durations=20 $(TESTS)

terraform: ## Terraform module tests (needs terraform from .terraform-version)
	uv run pytest packages/vecten/tests/test_terraform_modules.py -m terraform -q -n 4 --durations=20

browser: ## Playwright auth tests (needs: uv run --group browser playwright install --with-deps chromium webkit)
	uv run --group browser pytest packages/vecten-mcp/tests/test_oauth_browser.py packages/vecten/tests/test_eval_harness_person_tools.py -q

images: ## Build the base images locally
	uv run vecten dev build-images

plugin: ## Render the plugin and docs/agent-guide.md from the skills
	uv run vecten dev render-plugin --repo .

changelog: ## Release changes/ into CHANGELOG.md (make changelog VERSION=<x.y.z> [DATE=<yyyy-mm-dd>] [DRY_RUN=1])
	uv run --no-project python scripts/collect_changes.py '$(VERSION)' '$(or $(DATE),$(shell date +%F))' $(if $(DRY_RUN),--dry-run)

# Setting core.hooksPath would silently stop a developer's own hooks (a global hooksPath, or
# hooks in .git/hooks) from running, so with either present it only prints what to add.
hooks: ## Enable the repository's pre-commit hook, unless this clone already runs other hooks
	@set -euo pipefail; \
	current=$$(git config core.hooksPath || true); \
	default_dir=$$(git rev-parse --git-path hooks); \
	existing=$$(find "$$default_dir" -type f ! -name '*.sample' 2>/dev/null | head -n 1 || true); \
	if [ "$$current" = .githooks ]; then \
	  echo "pre-commit hook already enabled (core.hooksPath=.githooks)"; \
	elif [ -n "$$current" ] || [ -n "$$existing" ]; then \
	  echo "Not enabled: this clone already runs hooks from $${current:-$$default_dir}." >&2; \
	  echo "Add this line to your pre-commit hook instead: uv run --locked windbag check --staged" >&2; \
	else \
	  git config --local core.hooksPath .githooks; \
	  echo "pre-commit hook enabled (core.hooksPath=.githooks)"; \
	fi

preflight: ## CI's lint and unit jobs, before a push (BASE=<commit> sets the base for the base check and comment lint, as in a fork)
	@MAKE='$(PREFLIGHT_MAKE)' uv run --no-project python scripts/preflight.py --log-dir '$(PREFLIGHT_LOGS)'
