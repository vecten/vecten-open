# Contributing to Vecten Open

Thank you for looking. This page says what we merge, how to set up, how the tests are tiered,
and how a change to the requirements happens. Questions go to
[Discussions](https://github.com/vecten/vecten-open/discussions); bugs to
[Issues](https://github.com/vecten/vecten-open/issues) using the form there.

## What is welcome

- Bug fixes, with a test that fails before the fix.
- Documentation: a wrong sentence, a missing step, an unclear page.
- Tests, for behaviour the specs describe and the suite does not cover.
- Connectors, as [extensions](docs/extensions.md): a package the project installs, not code in
  this repository. Vecten Open ships no connectors of its own.

A new cloud, warehouse, CI host or orchestrator is outside the v0.1 scope and needs an issue
first, so we can agree the design before anyone writes it. The same goes for any change that
alters a requirement (see "Specs" below).

## Terms

By submitting a pull request you agree that your contribution is licensed under the
[Apache License 2.0](LICENSE), the licence of this repository, as its section 5 provides. We do
not ask for a contributor licence agreement or a sign-off line.

## Running from a checkout

The published package and images are the easy path (the README has it). From a checkout, build
the images locally and run the CLI through `uv`, from the checkout's root. It needs uv 0.9.25
or later: an older one fails with `Failed to parse` on `pyproject.toml` or `uv.lock`.

    uv sync --all-packages
    uv run vecten dev build-images
    uv run vecten init ../my-project --name my-project --users 5 --source hubspot
    checkout=$PWD && cd ../my-project
    uv run --project "$checkout" vecten up
    uv run --project "$checkout" vecten down

The plugin under `plugins/vecten`, the marketplace file and `docs/agent-guide.md` are rendered
from the skills in the `vecten` package. After editing a skill, run
`uv run vecten dev render-plugin --repo .` and commit the result; the suite fails while they
are out of sync.

## Tests

`make setup` installs the packages, enables the pre-commit hook and reports which tools each
test tier below still needs; `make setup BROWSERS=1` also installs Playwright's browsers.

The dev container in `.devcontainer/` has the pinned Python and Terraform, and installs the
packages when it is created. It keeps its virtual environment outside the checkout, so it never
replaces yours, and it leaves Git hooks alone: run `make hooks` to enable the pre-commit hook. Open
it from a full clone; in a Git worktree the packages install but Git does not work. Choose "vecten
with Docker" for the Docker tests and image builds. That one runs privileged, so do not treat it
as a sandbox for code you do not trust.

`make preflight` runs what CI's lint and unit jobs run: the lock sync, ruff, ty, the comment
lint on what your branch adds, the wheel and versions checks, and the unit suite. It first
checks that your branch has every commit of the open release branch (`main` for a hotfix), since
CI checks the merge with it, and stops there if it doesn't. When it can't reach the remote or
finds no single open release branch, it warns and runs the rest. `make help` lists the other targets, one per command below.

Lint with `uv run ruff check .` and `uv run ruff format --check .`, and type check with
`uv run ty check`, which CI runs and which must report nothing. Fix the type rather than
silencing the checker. A `# ty: ignore[<rule>]` is for two cases only, each with a comment
saying which: a third-party library whose own annotations are wrong, and a test that passes
invalid input on purpose to prove the code refuses it. The unit suite runs with no services:

    uv run pytest -m "not docker and not network and not terraform and not browser and not snowflake_live" -n auto --dist loadgroup

The other tiers are selected by marker and each needs something:

| Marker | Needs | Runs in CI |
|---|---|---|
| `docker` | a reachable Docker daemon | yes |
| `network` | GitHub and PyPI | yes |
| `terraform` | the `terraform` binary (1.16) and providers from the registry; set `TF_PLUGIN_CACHE_DIR=$HOME/.terraform.d/plugin-cache` | yes |
| `browser` | Playwright's Chromium and WebKit (`uv run --group browser playwright install --with-deps chromium webkit`) | yes |
| `snowflake_live` | a real Snowflake account and the maintainers' secrets | maintainers only |

No pull request may require a real cloud account to review or merge. Terraform changes are
checked with `terraform fmt`, `terraform validate` and the `terraform test` suites under each
module's `tests/`; real deploys happen on the maintainers' sandboxes before a release.

Write comments that explain the constraint that makes the code correct. Keep change history
in Git. The dev group includes
the windbag comment linter. Run `uv run windbag check --staged` before committing. CI uses the same staged check for the comments introduced by the entire
pull request; `make comments` runs that check locally on your committed branch. To audit existing comments too, run `uv run windbag check --all`. Both checks use
windbag's default rules.

CI also scans the commits a pull request adds for secrets with gitleaks and runs CodeQL. A test
fixture that has to look like a secret carries a `gitleaks:allow` comment on its line;
`.gitleaksignore` lists only findings in commits already on the release branches.

The `audit` workflow checks `uv.lock` for known vulnerabilities with `uv audit` when a pull
request changes the lock or a `pyproject.toml`, and daily. GitHub runs the daily check on `main`
only, so the open release branch's lock is checked only when it changes, and a failed daily run
notifies whoever last changed its schedule. It is not part of the required check, so a new
advisory does not block unrelated pull requests; fix a failure by upgrading the package
(`uv lock --upgrade-package <name>`). An advisory that does not reach Vecten is waived in
`.github/workflows/audit.yml` with a comment saying why: `--ignore <id>` when it has a fix,
`--ignore-until-fixed <id>` when it has none.

To enable the supplied pre-commit hook in a fresh clone, run
`git config --local core.hooksPath .githooks`. If you already use hooks, add
`uv run --locked windbag check --staged` to your existing pre-commit hook.

The root `.terraform-version` pins the exact Terraform version used by tfenv, tenv and repository CI.

Renovate (`renovate.json`) opens dependency pull requests against the open release branch on
the first of each month, for releases at least 14 days old, and at once for a security
advisory. One pull request re-resolves `uv.lock` within the declared ranges; the others move
the action pins in the workflows together with their copies in `versions.toml`, Playwright with
its CI image, uv, and Terraform patches. The ranges and images `versions.toml` promises stay
with `vecten dev bump-version`. An update to an action the publish workflow's images job runs
also needs `IMAGE_JOB_ACTIONS` in `test_publish_workflow.py` changed by hand, which is that
job's review.

`exclude-newer = "14 days"` in `pyproject.toml` holds every `uv lock` to releases at least 14
days old, yours included, except playwright, which moves with its CI image. A dependency, or a security fix, that needs a newer release adds the
package to `[tool.uv] exclude-newer-package` in the same pull request.

Renovate reads `renovate.json` from `main` only, so the app is installed once a release has
brought it there.

## Specs

The requirements the software is built to are in `.ai/openspec/specs/`, one folder per
capability, written as requirements with scenarios. They are the source of truth and the
tests follow them.

- A fix, a doc change or a test needs no spec change.
- A change in behaviour starts as an issue. Once agreed, it becomes an OpenSpec change under
  `.ai/openspec/changes/<name>/` with a delta spec, a design and a task list, in the same pull
  request as the code. The [OpenSpec](https://github.com/Fission-AI/OpenSpec) CLI generates
  the scaffolding, but a hand-written delta in the same shape is fine.
- The pull request that ticks a change's last task also archives it: it merges the delta into
  `.ai/openspec/specs/` and moves the folder to
  `.ai/openspec/changes/archive/<YYYY-MM-DD>-<name>/`. A live check the test accounts cannot
  run moves to a `live-checks.md` beside the archived tasks, linked from the task it came from.
  `packages/vecten/tests/test_openspec.py` fails while a finished change is outside the archive
  or a requirement or scenario an archived change specified is missing from the specs. It
  also fails while a requirement an archived change removed is still there. When a later
  change deliberately removes, renames or rewrites one, or adds a removed one again, record
  which change replaced it in `.ai/openspec/changes/archive/superseded.toml`.

## Agents

Pull requests written with an AI agent are welcome; this is how the project itself is built.
The human who opens the pull request is responsible for it: they have read the diff, run the
tests, and can answer questions about it. `AGENTS.md` at the root holds the commands and rules
an agent needs in this repository.

## Branches

Work for the next version lands on its release branch, `release/<version>`; with 0.1.0
released, that is `release/0.1.1`. Branch from it and open your pull request against it.
`main` holds released code only: every commit on it is a release or a security hotfix, and CI
fails a pull request to `main` from any other branch. The maintainers are
[@m-puchala](https://github.com/m-puchala) and [@haxoza](https://github.com/haxoza).

| Pull request into | From | Needs | Merged as |
|---|---|---|---|
| `release/<version>` | any branch or fork | a maintainer's approval; a maintainer's own pull request needs none | a squash |
| `main` | `release/<version>` | the other maintainer's approval | a merge commit |
| `main` | `hotfix/<name>` | the other maintainer's approval | a squash |
| none | `rc/<version>rcN`, created by the release tooling for a release candidate | nothing | never merged; deleted after the release |

Every merge also needs CI green, and no one bypasses that, the maintainers included. One
release branch is open at a time. It opens as the next
patch version; when a breaking change is accepted, a maintainer renames it to the next minor
(`release/0.2.0`), which GitHub carries over to the open pull requests.
GitHub deletes a pull request's branch when it merges, a release branch included once it
reaches `main`, so the next release branch is made before that (Releasing, step 3). Restore
any other branch from its pull request page if work continues on it.

A hotfix is for a vulnerability handled under [SECURITY.md](SECURITY.md) and nothing else: an
urgent bug that is not a vulnerability goes to the release branch. A maintainer opens the
`hotfix/<name>` branch from `main`.

## Commits and pull requests

Commit messages follow [Conventional Commits](https://www.conventionalcommits.org/)
(`fix(mcp): …`, `docs: …`). The template asks what changed, why, which tests ran and whether a
spec or a doc moved. A change a user would notice adds a changelog fragment, one file under
[changes/](changes/README.md), in the same pull request.
Name the issue a pull request fixes with a closing keyword at the start of a line or sentence
(`Fixes #123.`); the issue closes when the pull request merges into the release branch, not
when the release reaches `main`. A keyword in inline code, a code block or a quote closes nothing.

## Releasing

For maintainers. Versions follow [Semantic Versioning](https://semver.org/), the four
distributions share one, and the tag is `v<version>`.

1. As the last commit on the release branch: run `make changelog VERSION=<version>`, which
   moves the fragments in `changes/` and any `[Unreleased]` entries under
   `## [<version>] - <date>` and updates the compare links (`DRY_RUN=1` shows it first), run
   `uv run vecten dev bump-version <version>` and confirm the lock with
   `uv sync --locked --all-packages`. Until this commit the branch reports the released
   version.
2. Open the pull request from the release branch to `main`; the other maintainer approves it.
3. Before it merges, create `release/<next patch>` at the release branch's head and move every
   open pull request onto it:

   ```sh
   gh api -X POST repos/vecten/vecten-open/git/refs \
     -f ref=refs/heads/release/<next patch> -f sha=<the release branch's head>
   gh pr edit <number> --repo vecten/vecten-open --base release/<next patch>
   ```

   Merging deletes the release branch. A pull request still based on it moves onto `main`,
   or is closed when the fork it came from no longer exists, and then only its author can
   open it again.
   Close Renovate's open pull requests instead of moving them: it opens them again against
   the new branch in its next monthly window, or at once for a security advisory.
4. Merge the pull request to `main` with a merge commit.
5. Tag the merge commit `v<version>` with an annotated tag and push the tag. The Terraform
   modules are fetched by this tag, so nothing deploys from the version before it exists.
   Pushing the tag starts the `publish` workflow, which refuses a tag that does not name the
   version in the tree, does not sit on `main` or has no section of its own in the changelog.
6. Approve the `publish` run in the `release` environment. A release takes one approval, for
   the packages: the run waits for it before anything is published, then publishes the
   packages to PyPI. The images build after that with no approval of their own and can take
   long (up to three hours: the arm64 builds run under emulation); they are pushed to
   `ghcr.io/vecten` and checked to hold both platforms. The `verify` job then installs the
   published version. Once `verify` is green, the `release-page` job creates the version's
   GitHub Release from its changelog section, and the release is done when that job is green.
   A candidate gets no Release. Nothing is published by hand. The one-time setup the workflow relies on is in `docs/releasing.md`.

A hotfix carries its own version: the `hotfix/<name>` branch takes the next patch version, with
the same bump and changelog entry as step 1, and is tagged and published as steps 5 and 6.
The open release branch is then renamed to the patch version after it, and a pull request
brings `main` into it as a merge commit. A squash would leave the hotfix out of the branch's
history, and the next release would conflict in every file the bump edits.

## What to expect

We read every new issue and pull request within five working days. Releases are cut by the
maintainers; the [changelog](CHANGELOG.md) says what shipped, and [changes/](changes/) holds
what has merged for the next release.
