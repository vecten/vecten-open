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
WORKFLOWS = .github/workflows
BROWSERS =
# The recipe names this, not MAKE itself: a recipe line naming MAKE runs even under make -n,
# so a dry run would start every step.
PREFLIGHT_MAKE := $(MAKE)

.PHONY: help setup sync lint format comments wheels versions test e2e terraform browser images plugin workflows preflight hooks

help: ## List the targets
	@grep -E '^[a-z0-9-]+:.*## ' $(MAKEFILE_LIST) | awk -F ':.*## ' '{printf "  %-10s %s\n", $$1, $$2}'

setup: ## One-time setup: packages, the pre-commit hook, a tool check (BROWSERS=1 adds Playwright's browsers)
	uv sync --locked --all-packages --quiet
	git config --local core.hooksPath .githooks
	$(if $(BROWSERS),uv run --group browser playwright install chromium webkit)
	@uv run --no-project python scripts/check_tools.py

sync: ## Install every package and the dev group from the lock
	uv sync --locked --all-packages

lint: ## Ruff lint and format check of the working tree
	uv run ruff check .
	uv run ruff format --check .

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
	uv run pytest -m "$(UNIT_MARKERS)" -q -n auto --dist loadgroup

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

# Not a preflight step yet: CI audits only the workflows whose findings are fixed, and the
# default here covers them all.
workflows: ## Security audit of GitHub workflows with zizmor (make workflows WORKFLOWS=<paths>)
	uv run zizmor $(WORKFLOWS)

hooks: ## Enable the repository's pre-commit hook in this clone
	git config --local core.hooksPath .githooks

preflight: ## CI's lint and unit jobs, before a push: one line per step, failing logs, a summary
	@MAKE='$(PREFLIGHT_MAKE)' uv run --no-project python scripts/preflight.py --log-dir '$(PREFLIGHT_LOGS)'
