# Codex pull request review

The `codex-review` workflow asks an OpenAI Codex model to review a pull request and posts the
answer as a comment. The review is advice for the human reviewer; it approves nothing and
blocks nothing, and the maintainer's approval rules in [CONTRIBUTING.md](../CONTRIBUTING.md)
are unchanged.

Every review is paid for from the maintainers' OpenAI project, and this repository is public.
The setup below is built so that a stranger cannot spend that budget or read the key.

## When a review runs

A review runs only for a GitHub login in the `CODEX_REVIEW_USERS` repository variable. For
anyone else the workflow's job is skipped.

| Trigger | Who | When |
|---|---|---|
| automatic | a listed login, on a pull request from a branch of this repository | opened, reopened, or marked ready for review; drafts are skipped |
| `codex-review` label | a listed login adds it, on any pull request, forks included | on the label being added; remove and add it again for another review |
| `/codex-review` comment | a listed login comments it, on any pull request, forks included | on the comment |

A new push to a pull request does not start a review, so a pull request pushed thirty times is
not reviewed thirty times. Ask for a fresh review with the label or the comment.

The comment trigger runs the workflow as it is on `main`, as GitHub does for every comment
event, so it starts working once this workflow has been released. The other two work from the
release branch.

## What protects the key and the budget

- **Who can start it.** Only the logins in `CODEX_REVIEW_USERS` can start a review through
  the automatic trigger, the label or the comment, so a collaborator added later cannot start
  one without a settings change. The list does not keep the key from anyone who can push a
  branch here: a pull request from a branch of this repository runs that branch's copy of the
  workflow, so a writer can edit it to drop the check and read the key. Grant write access
  accordingly.
- **No pull request code runs next to the key.** The review job checks out the pull request's
  base branch and reads the change as a diff file. A fork's `AGENTS.md`, scripts or workflow
  changes are never checked out in a job that holds the key.
- **The key stays out of reach of the model.** `openai/codex-action` hands the key to a local
  proxy and runs Codex without it in its environment, with sudo removed (`drop-sudo`) so that it
  cannot read the proxy's memory, and with the `:read-only` permission profile, which allows no
  file writes and no network.
- **The job that writes to the pull request never sees the key.** The review job has
  `contents: read` and `pull-requests: read`; a second job, without the key, posts the comment.
- **Size and time limits.** A diff over `CODEX_REVIEW_MAX_DIFF_BYTES` fails the run before the
  model is called, and the review job stops after 15 minutes.
- **Limits on the OpenAI project** (budget, model allowlist, rate limits) bound the cost
  whatever else goes wrong.

What this does not prevent: the author of a pull request writes its diff, so they can try to
steer what the review says (prompt injection). The review can be wrong or manipulated; treat
it as one more reviewer's opinion.

## One-time setup

An administrator of `vecten/vecten-open` and of the OpenAI organisation does this once.

1. In the OpenAI platform, create a project used only for this workflow, for example
   `vecten-open-codex-review`. Under its limits, set a monthly budget, allow only the model the
   workflow uses, and set rate limits for it. Check on that page whether the budget refuses
   requests once reached or only sends alerts; if it only alerts, the model allowlist and rate
   limits are what bound the spend, so keep them tight. Confirm: the project's limits page
   shows all three.
2. In that project, create a service-account API key. Do not reuse a key from another project.
3. Store it as the repository secret `OPENAI_API_KEY`:

       gh secret set OPENAI_API_KEY --repo vecten/vecten-open

   `gh` reads the value from the prompt, so it does not land in your shell history.
4. Set the repository variables:

       gh variable set CODEX_REVIEW_USERS --repo vecten/vecten-open --body '["login-one","login-two"]'
       gh variable set CODEX_REVIEW_MODEL --repo vecten/vecten-open --body '<model>'
       gh variable set CODEX_REVIEW_EFFORT --repo vecten/vecten-open --body 'medium'
       gh variable set CODEX_REVIEW_MAX_DIFF_BYTES --repo vecten/vecten-open --body '200000'

   `CODEX_REVIEW_USERS` is a JSON array of GitHub logins. A value that is not valid JSON
   fails the workflow on every comment and label in the repository, and a JSON string
   (`"login"`) would let in any login that is part of it. Choose the model from the ones the OpenAI project can use. Confirm:
   `gh variable list --repo vecten/vecten-open`, and

       gh variable get CODEX_REVIEW_USERS --repo vecten/vecten-open | jq -e 'type == "array" and all(type == "string")'

   prints `true`.
5. Create the label:

       gh label create codex-review --repo vecten/vecten-open --description "Ask Codex to review this pull request"

6. Under Settings → Actions → General, keep "Require approval for all external contributors"
   on, so a fork's own workflow changes do not run unattended.

To add or remove a reviewer, change `CODEX_REVIEW_USERS`. To stop all reviews at once, set it to
`[]`. If the key may have leaked, revoke it in the OpenAI project and store a new one.
