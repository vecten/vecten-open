# Releasing

A release's live checks deploy real environments to AWS, Scaleway and Azure, on Postgres and on
Snowflake, and an agent on your laptop runs them with access of its own to dedicated test
accounts. This page holds all of it. [One-time setup](#one-time-setup) is the maintainer's:
the copy of the tools the agent runs, the accounts and identities, the credential home that
holds them, and the GitHub rules around them. [Settings](#settings) gives the Claude Code
settings that let the agent use them without asking, what bounds the commands it runs and
where those bounds stop. [Running the live checks](#running-the-live-checks) is the agent's
runbook for a release, and [The results file](#the-results-file) the record it keeps.

## One-time setup

You do this alone, once, in one sitting, working down the list. Every item ends with how to
confirm it, so you can stop at any item and know where you are. Have these open:

- the AWS management account of your AWS Organization, and the AWS account that holds the
  existing sandbox DNS zone (to delegate two subdomains from it);
- the Scaleway console, as an owner of the test organisation;
- the Azure portal, signed in with an account that can create a subscription and holds Owner on
  it, and the DNS provider of the parent zone of `<azure-zone>`;
- the Google Cloud console, signed in with an account of the company's Google Cloud
  organization that can create projects there and link them to a billing account, and the DNS
  provider of the parent zone of `<gcp-zone>`;
- Snowsight, as ACCOUNTADMIN of the sandbox Snowflake account;
- GitHub, signed in as an owner of the `vecten` organisation and an administrator of
  `vecten/vecten-open`;
- PyPI and TestPyPI, signed in as an owner of the four projects;
- the Google Cloud console project that holds the OAuth client the deployed environments sign
  in with;
- a terminal at the root of a checkout of this repository, with `uv`, `aws` (version 2),
  `scw`, `az` (the Azure CLI), `gcloud` (the Google Cloud CLI), `snow` (the Snowflake CLI), `gh`, `git`, `terraform`, `openssl`,
  `jq` and `dig` on the `PATH`. `terraform` is the version `terraform/` requires (`required_version`, 1.16 for
  0.1.2); an older one refuses every plan and destroy the run makes from the laptop.

This repository is public, so this page uses placeholders. The real values go in `allow.toml`
and the other files of the credential home, which live only on your laptop:

| Placeholder | Meaning |
|---|---|
| `<sandbox-zone>` | The existing public DNS zone for sandbox deployments |
| `<aws-zone>` | A new subdomain of it for AWS, such as `aws.<sandbox-zone>` |
| `<scaleway-zone>` | A new subdomain of it for Scaleway, such as `scw.<sandbox-zone>` |
| `<livecheck-account-id>` | The 12-digit ID of the new AWS member account |
| `<scaleway-org-id>` | The ID of the Scaleway test organisation |
| `<azure-zone>` | A new public zone for Azure, delegated from its parent zone, such as `azure.<sandbox-zone>` |
| `<azure-tenant-id>` | The ID of the Microsoft Entra directory (tenant) holding the Azure test subscription |
| `<azure-subscription-id>` | The ID of the Azure subscription used only for live checks |
| `<gcp-zone>` | A new public zone for Google Cloud, delegated from its parent zone, such as `gcp.<sandbox-zone>` |
| `<project-pg>` | The ID of the Google Cloud project for the `gcp-postgres` environment, which also holds `<gcp-zone>` |
| `<project-bq>` | The ID of the Google Cloud project for the `gcp-bigquery` environment |
| `<snowflake-account>` | What `select current_account();` returns in the sandbox account |
| `<sandbox-org>` | The new GitHub organisation for sandbox repositories |
| `<upstream-app>` | The slug of the GitHub App installed on `vecten/vecten-open` |

1. **The tools copy.** The agent runs every live-check command from a second clone of this
   repository that only you update, so that it cannot change the code the
   [Settings](#settings) let it run without asking. Clone it to `~/vecten-live-tools`, on the
   branch that carries `scripts/live/`: the open release branch, until the tooling is on
   `main`. Then give it its own environment:

   ```sh
   git clone https://github.com/vecten/vecten-open.git ~/vecten-live-tools
   git -C ~/vecten-live-tools switch release/<X.Y.Z>   # skip once the tooling is on main
   (cd ~/vecten-live-tools && uv sync --locked --all-packages)
   ```

   The copy's interpreter, `.venv/bin/python` and the Python installation it points at, must
   be one the agent cannot write: Python loads code from that installation (a
   `sitecustomize.py`, say) before the wrapper runs a single check. Every command the wrapper
   starts is denied writing that installation, and denied renaming any directory above it, so
   it cannot be moved aside, changed and moved back. The agent's own shell commands, in the
   command sandbox, cannot write it while it lies outside the checkout and `~/vecten-sandbox`.
   `doctor` fails when it lies inside the directory `doctor` runs from or inside
   `~/vecten-sandbox`.

   Update it yourself, after a change to `scripts/live/` merges into its branch: `git pull`,
   then `uv sync --locked --all-packages`, both in `~/vecten-live-tools`. Never work in it: it
   is not a checkout to edit, build in or switch, the settings deny the agent's file-editing
   tools there, and the wrapper refuses to run a credentialed command from inside it. Every
   other step on this page runs in the checkout you work in.

   Confirm: from the checkout, `~/vecten-live-tools/scripts/live/live doctor` prints
   `tools ok: <the copy's path> at <its commit>` as its first line, and `tools FAIL: …` when
   the copy is run from inside itself or its interpreter lies where the agent writes. Until the
   next item makes the credential home, it then stops with `access: no credential home at …`
   (exit 3).

2. **The credential home.** In the terminal you use for this whole list, make every new file
   owner-only and create the directory layout:

   ```sh
   umask 077
   LIVE=~/.config/vecten-livecheck
   mkdir -p $LIVE/aws $LIVE/scw $LIVE/azure/cli $LIVE/gcp/cli $LIVE/snowflake $LIVE/github/gh \
     $LIVE/google $LIVE/git
   chmod 700 $LIVE
   touch $LIVE/allow.toml
   ```

   `LIVE` is shorthand for the commands on this page only; in a new terminal, run the first
   two lines again. `allow.toml` lists the identities the wrapper (`scripts/live/access.py` of
   the tools copy, which its launcher `scripts/live/live` starts) accepts; you add one table to
   it at each of the next steps. The wrapper creates `cache/` (minted GitHub tokens), `home/`
   (the home directory of every command it runs with the test credentials) and `home-plain/`
   (that of every command it runs without them) itself. `VECTEN_LIVE_HOME` names
   another directory instead, but every path on this page, and the `denyRead` and `Read` deny
   entries under [Settings](#settings), assume the default.

   Confirm: `~/vecten-live-tools/scripts/live/live doctor` prints nine lines. The first is
   the `tools ok` line of item 1; the seven identity lines say
   `FAIL: not configured in allow.toml` for now; the last says `os-sandbox ok`, which proves
   this Mac can start the sandbox the wrapper runs commands in.

3. **AWS.**
   - In the management account, AWS Organizations, add a new member account used for nothing
     but live checks. Note its account ID, `<livecheck-account-id>`.
   - Switch role into it (`OrganizationAccountAccessRole`). In IAM, create the user
     `livecheck` without console access, attach `AdministratorAccess` directly, and create one
     access key for the command line interface.
   - Store the key as profile `livecheck` in the credential home; `aws configure` prompts for
     the key, so it never lands in your shell history:

     ```sh
     AWS_CONFIG_FILE=$LIVE/aws/config AWS_SHARED_CREDENTIALS_FILE=$LIVE/aws/credentials \
       aws configure --profile livecheck
     ```

     Give it the region you deploy sandbox projects to.
   - In Route 53 of the new account, create a public hosted zone `<aws-zone>`. In the account
     that holds `<sandbox-zone>`, add an `NS` record named `<aws-zone>` whose values are the
     four name servers of the new zone.
   - In the management account, AWS Budgets, create a monthly cost budget of $60 filtered to
     the linked account `<livecheck-account-id>`, with an alert to your email at 100% of
     actual cost.
   - Add to `allow.toml` (quoted: an account ID is a string and may start with 0):

     ```toml
     [aws]
     account_id = "<livecheck-account-id>"
     ```

   Confirm: `doctor` prints `aws ok`; `dig +short NS <aws-zone>` prints the four name servers
   of the new zone; the Budgets page lists the budget with your email on its alert.

4. **Scaleway.**
   - Confirm that the existing sandbox API key belongs to an organisation that holds only test
     resources: in the console, look through every project of that organisation, and check
     under IAM that the key's bearer belongs to it. Note the organisation's ID,
     `<scaleway-org-id>`.
   - Move that key's profile from your own `~/.config/scw/config.yaml` into
     `$LIVE/scw/config.yaml`, at the top level of the file rather than under `profiles:`. The
     wrapper names no Scaleway profile, so `scw` reads the top-level one:

     ```yaml
     access_key: <access key>
     secret_key: <secret key>
     default_organization_id: <scaleway-org-id>
     default_project_id: <a project of that organisation>
     default_region: fr-par
     default_zone: fr-par-1
     ```

   - In Domains and DNS, add `<scaleway-zone>` as an external domain in a project of that
     organisation (`vecten bootstrap` refuses a zone that no project of the organisation
     holds). Add the records the console asks for to `<sandbox-zone>`: a validation `TXT`
     record and an `NS` record naming Scaleway's name servers
     (not yet tried against a live account).
   - In the console's billing section, add a consumption alert to your email at a monthly
     amount near the $60 run ceiling (not yet tried against a live account).
   - Add to `allow.toml`:

     ```toml
     [scaleway]
     organization_id = "<scaleway-org-id>"
     ```

   Confirm: `doctor` prints `scaleway ok` (every project the key can list belongs to
   `<scaleway-org-id>`); `dig +short NS <scaleway-zone>` prints Scaleway's name servers and the
   console shows the zone as active; the billing alert is listed.

5. **Azure.**
   - In the Azure portal, create a subscription used for nothing but live checks. Note its ID,
     `<azure-subscription-id>`, and the ID of the directory it belongs to, `<azure-tenant-id>`.
     An existing directory will do: the checks create nothing at directory level. Give every
     account that administers the subscription a password and a second sign-in method; an
     account whose only sign-in is a passkey nobody can find locks the subscription for good.
   - Sign in as yourself (`az login`). `az ad sp create-for-rbac` takes over an application
     or service principal that already has the name it is given, deleting the application's
     passwords and making the principal Owner, so first check that both
     `az ad app list --display-name vecten-livecheck --query '[].appId' -o tsv` and
     `az ad sp list --display-name vecten-livecheck --query '[].appId' -o tsv` print nothing;
     if either prints an ID, use another name below. Then create the live-check
     service principal, Owner on that one subscription, and sign the credential home's own `az`
     folder in as it. The secret goes straight into the credential home, never into your shell
     history:

     ```sh
     SUB=<azure-subscription-id>
     az ad sp create-for-rbac --name vecten-livecheck --role Owner \
       --scopes /subscriptions/$SUB --years 1 -o json > $LIVE/azure/livecheck.json
     export AZURE_CONFIG_DIR=$LIVE/azure/cli
     az login --service-principal -o none \
       -u "$(jq -r .appId $LIVE/azure/livecheck.json)" \
       -p "$(jq -r .password $LIVE/azure/livecheck.json)" \
       -t "$(jq -r .tenant $LIVE/azure/livecheck.json)"
     az account set -s $SUB
     ```

     The new role takes about a minute to reach the sign-in: if `az login` says the principal
     has no subscription, wait and run it again. Keep `livecheck.json`: the wrapper gives its
     secret to Terraform, whose Azure provider takes a service principal by its secret rather
     than through the `az` sign-in, and refuses to unless `az` is signed in as the same
     principal. The secret expires after a year; then `doctor` fails at its `azure` line.
     The secret belongs to the application, not to its service principal, so it is replaced
     there: under your own login, `az ad app credential reset --id <appId> --years 1 -o json >
     $LIVE/azure/livecheck.json` removes the old one and writes the new one. Confirm that
     `az ad app credential list --id <appId> --query 'length(@)'` prints 1 and
     `az ad sp credential list --id <appId> --query 'length(@)'` prints 0, then run the
     `export AZURE_CONFIG_DIR`, `az login --service-principal` and `az account set` lines above
     again, and `unset AZURE_CONFIG_DIR`.
   - Still as the service principal, register the resource providers the deployment uses and
     create the group for the DNS zone:

     ```sh
     for p in Microsoft.Compute Microsoft.Network Microsoft.Storage Microsoft.KeyVault \
         Microsoft.DBforPostgreSQL Microsoft.ManagedIdentity; do
       az provider register -n $p -o none
     done
     az group create -n vecten-livecheck-dns -l polandcentral -o none
     az network dns zone create -g vecten-livecheck-dns -n <azure-zone> -o none
     az network dns zone show -g vecten-livecheck-dns -n <azure-zone> --query nameServers
     unset AZURE_CONFIG_DIR
     ```

     In the parent zone of `<azure-zone>`, add an `NS` record named `<azure-zone>` whose values
     are the four name servers the last command printed.
   - In Cost Management, Budgets, create a monthly budget of $60 on the subscription, with an
     alert to your email at 100% of actual cost.
   - Add to `allow.toml`:

     ```toml
     [azure]
     tenant_id = "<azure-tenant-id>"
     subscription_id = "<azure-subscription-id>"
     ```

   Confirm: `doctor` prints `azure ok` (Azure itself lists `<azure-subscription-id>`, in
   `<azure-tenant-id>`, as the only subscription the service principal reaches, and `az`
   holds no sign-in except the one of `livecheck.json`'s principal to that subscription);
   `dig +short NS <azure-zone>` prints the four name servers; the Budgets page
   lists the budget with your email on its alert.

6. **Google Cloud.**
   - Use the company's Google Cloud organization, the one behind its Workspace domain. In the
     console (https://console.cloud.google.com/projectcreate), create two projects in that
     organization, both linked to a billing account with a card on file, not a free trial:
     `<project-pg>`, for the `gcp-postgres` environment and the DNS zone, and `<project-bq>`,
     for the `gcp-bigquery` environment. Project IDs are global, so give each a suffix.
   - Sign in as yourself (`gcloud auth login`). Then create the live-check service account,
     make it Owner of both projects, write its key into the credential home and sign the
     credential home's own `gcloud` folder in as it. The key goes straight into the credential
     home, never into your shell history:

     ```sh
     A=<project-pg>
     B=<project-bq>
     SA=vecten-livecheck@$A.iam.gserviceaccount.com
     gcloud iam service-accounts create vecten-livecheck --project $A
     for P in $A $B; do
       gcloud projects add-iam-policy-binding $P --member serviceAccount:$SA \
         --role roles/owner --condition None --quiet > /dev/null
     done
     gcloud iam service-accounts keys create $LIVE/gcp/livecheck.json --iam-account $SA
     CLOUDSDK_CONFIG=$LIVE/gcp/cli \
       gcloud auth activate-service-account --key-file $LIVE/gcp/livecheck.json
     ```

     If the organization forbids service account keys (`iam.disableServiceAccountKeyCreation`,
     on by default in organizations created after May 2024), the key step fails: lift that
     policy for `<project-pg>` only, in the console under IAM, Organization policies, and run
     the last two commands again. Keep `livecheck.json`: the wrapper gives it to Terraform and
     the Google client libraries, and refuses to unless it is a service account key of the
     account `allow.toml` names and the `gcloud` folder holds that account's sign-in and no
     other. The key does not expire.
   - Still as yourself, enable the APIs the sweep needs in both projects (bootstrap enables
     the product's own), then create the DNS zone in `<project-pg>`:

     ```sh
     for P in $A $B; do
       gcloud services enable cloudasset.googleapis.com cloudresourcemanager.googleapis.com \
         serviceusage.googleapis.com --project $P
     done
     gcloud services enable dns.googleapis.com --project $A
     gcloud dns managed-zones create gcp-sandbox --dns-name <gcp-zone>. \
       --description "Vecten live checks" --project $A
     gcloud dns managed-zones describe gcp-sandbox --project $A --format "value(nameServers)"
     ```

     In the parent zone of `<gcp-zone>`, add an `NS` record named `<gcp-zone>` whose values
     are the name servers the last command printed.
   - In the console under Billing, Budgets and alerts, create a budget of $60 a month covering
     both projects, with an alert to your email at 100% of actual spend.
   - Add to `allow.toml`:

     ```toml
     [gcp]
     projects = ["<project-pg>", "<project-bq>"]
     service_account = "vecten-livecheck@<project-pg>.iam.gserviceaccount.com"
     ```

   Confirm: `doctor` prints `gcp ok` (the `gcloud` folder holds only the live-check account's
   sign-in, every project that account lists is one of the two, and `livecheck.json` is that
   account's key); `dig +short NS <gcp-zone>` prints Google's name servers; the budget lists
   both projects with your email on its alert.

7. **Snowflake.**
   - Move your connection to the sandbox account out of your own Snowflake configuration
     (`~/.snowflake/`, `~/.config/snowflake/` or `~/Library/Application Support/snowflake/`)
     into `$LIVE/snowflake/connections.toml`, as the table `[livecheck]` (the connection the
     wrapper names, as it names the AWS profile `livecheck`), and move its private key file
     into `$LIVE/snowflake/` beside it. Change the connection's key path (`private_key_file`)
     to the key's new absolute path: the wrapper's sandbox denies every command all three of
     those directories, so a key left there cannot be read. Create an empty
     `$LIVE/snowflake/config.toml` too (`touch $LIVE/snowflake/config.toml`): `snow` writes
     that file when it is missing, and a wrapped command cannot write the credential home
     outside `snowflake/logs/`, so without it every wrapped command would be refused at the
     Snowflake check. Then `chmod 600 $LIVE/snowflake/*`, since `snow` rejects a
     configuration file others can read (not yet tried against a live account).
   - In a Snowsight worksheet in the sandbox account, run `select current_account();` and
     note the result, `<snowflake-account>`.
   - Add a resource monitor that notifies you (not yet tried against a live account).
     Run this as role ACCOUNTADMIN; it needs no database, schema or warehouse. Choose a credit
     quota that comes to roughly $60 at your account's credit price:

     ```sql
     USE ROLE ACCOUNTADMIN;
     CREATE RESOURCE MONITOR livecheck_monthly
       WITH CREDIT_QUOTA = <credits>
       FREQUENCY = MONTHLY
       START_TIMESTAMP = IMMEDIATELY
       TRIGGERS ON 80 PERCENT DO NOTIFY
                ON 100 PERCENT DO NOTIFY;
     ALTER ACCOUNT SET RESOURCE_MONITOR = livecheck_monthly;
     ```

     Snowflake emails account administrators who have a verified email address and have
     turned on notifications in their Snowsight profile; check both for your user.
   - Add to `allow.toml` (case does not matter):

     ```toml
     [snowflake]
     account = "<snowflake-account>"
     ```

   Confirm: `doctor` prints `snowflake ok`; `SHOW RESOURCE MONITORS;` lists
   `livecheck_monthly` at level `ACCOUNT`.

8. **The GitHub sandbox organisation.**
   - Create a new free organisation, `<sandbox-org>`. It holds only sandbox repositories,
     which are public, because a free organisation gives environments to public repositories
     only and `vecten bootstrap` creates one.
   - In its settings, Actions, General: under the approval of workflow runs from fork pull
     requests, require approval for all outside collaborators, so a stranger's pull request
     runs nothing (not yet tried against a live account).
   - In its settings, Developer settings, GitHub Apps, create an App owned by
     `<sandbox-org>`, installable only on that account, with its webhook turned off and these
     repository permissions: Administration, Contents, Actions, Secrets, Variables,
     Environments, Workflows and Pull requests read and write; Metadata read. Note its App ID.
   - Generate a private key for it (the browser downloads a `.pem` file) and install it on
     `<sandbox-org>` with access to all repositories. The installation's settings page has the
     installation ID at the end of its address.
   - Move the key into the credential home and describe the App beside it; `key` is a file
     name in the same directory:

     ```sh
     mv ~/Downloads/<the downloaded key>.pem $LIVE/github/sandbox.pem
     ```

     ```toml
     # $LIVE/github/sandbox.toml
     app_id = "<App ID>"
     installation_id = "<installation ID>"
     key = "sandbox.pem"
     ```

   - Add to `allow.toml`:

     ```toml
     [github]
     sandbox_org = "<sandbox-org>"
     upstream_repo = "vecten/vecten-open"
     ```

   Confirm: `doctor` prints `github-sandbox ok`: the App mints a token and every repository it
   reaches is in `<sandbox-org>` (none yet is fine). `github-upstream` still fails until the
   next item.

9. **GitHub, `vecten/vecten-open`.**
   - Create a second App, owned by the `vecten` organisation, with its webhook turned off and
     these repository permissions: Contents, Pull requests and Actions read and write; Metadata
     read. Leave Workflows at No access. Install it on `vecten/vecten-open` only. Its slug is
     `<upstream-app>`. Generate its key and describe it as in the previous item, in
     `$LIVE/github/upstream.pem` and `$LIVE/github/upstream.toml`.

     Without the Workflows permission, GitHub refuses a push of the App's whose commits add or
     change a file under `.github/workflows/`. So a workflow that runs on the App's pushes is
     some version a maintainer wrote, not necessarily the current one, and only as far as
     GitHub's check behaves as the test before the packages step shows. Two things follow. A
     fix that touches `.github/workflows/` is pushed by you, not the agent
     ([Findings](#findings) says how the agent hands it over). And the first candidate can
     only be cut once `publish.yml` is on the release branch, since the App cannot push a
     candidate branch that adds it.
   - Import the two tag rulesets checked in beside the branch rulesets: in the repository's
     settings, Rules, Rulesets, New ruleset, Import a ruleset, once with
     `.github/rulesets/release-tags.json` and once with `.github/rulesets/candidate-tags.json`.
     The first restricts creating, updating and deleting tags that match `v*` but not
     `v*rc*`, and only the repository's Admin role, which only the maintainers hold, bypasses
     it: release tags are yours alone. The second restricts updating and deleting tags that
     match `v*rc*`, and nothing bypasses it: the App can push a candidate tag, but once pushed
     the tag cannot be moved or removed.
   - Open the branch rulesets on `main` and `release/*` and confirm that `<upstream-app>` is
     not in either bypass list.
   - In Environments, create `candidate` with no protection rules, and `release` with the
     maintainers as required reviewers and, under Deployment branches and tags, Selected
     branches and tags with two tag rules, `v*.*.[0-9]` and `v*.*.[0-9][0-9]`. Release tags
     match them and candidate tags (`v<version>rcN`) do not, so no candidate's run can
     deploy to `release`. The `publish` workflow publishes candidates from the first; from the
     second it publishes a release after one approval, yours, of its packages job, and the
     images follow without another.
   - List the repository's Actions secrets and variables (`gh secret list --repo
     vecten/vecten-open` and `gh variable list --repo vecten/vecten-open`). The workflows that
     run on the App's pushes run the code it pushed, and that code can read every
     repository-level secret a workflow hands it, so any that is not a credential of the test
     accounts moves into an environment with required reviewers, such as `release`.
   - Before the next step, test what GitHub's Workflows check covers. The registry permission
     of the next step is repository-wide and holds for any version of any workflow, and an
     earlier version of `publish.yml` whose `images` job runs tree code
     (`uv run vecten dev build-images --push`) is part of this repository's history: the
     earlier commits of the pull request that brought in the current one carry it, and they
     stay reachable through that pull request's ref after a squash merge. On a throwaway
     repository you own, with a throwaway App that has Contents read and write and no
     Workflows permission, installed on that repository only (not yet tried against a live
     account):
     1. Commit a workflow file `.github/workflows/probe.yml`, then a second commit that changes
        it, both pushed as yourself to the default branch.
     2. (a) An older workflow under a new commit: branch `probe-a` from the first commit,
        change a file outside `.github/`, commit, tag it `v0.0.1rc1`, and push the branch and
        the tag with the App's installation token:

        ```sh
        git push https://x-access-token:<token>@github.com/<you>/<throwaway> probe-a v0.0.1rc1
        ```

     3. (b) A stranger's commit: from another account's fork, open a pull request whose commit
        changes `.github/workflows/probe.yml`; fetch it with
        `git fetch origin pull/<number>/head`, tag it with `git tag v0.0.2rc1 FETCH_HEAD`, and
        push the tag with the App's token as in (a).

     Refused looks like this, for each ref pushed, and no such ref appears on the repository:

     ```text
     ! [remote rejected] probe-a -> probe-a (refusing to allow a GitHub App to create or
     update workflow `.github/workflows/probe.yml` without `workflows` permission)
     ```

     If GitHub refuses both, the arrangement holds as this item describes:
     continue with the next step. If it accepts either, do not give the repository's Actions
     the Write role. The alternative, not built, is a registry credential stored in a GitHub
     environment whose deployments are limited to the default branch, used by a workflow that
     runs from the default branch after the tag's run has built the images (a `workflow_run`
     workflow), so that no workflow at a tag ever holds it. It can only work once that
     workflow is on `main`; until then the maintainer pushes candidate images.
   - In the `vecten` organisation's packages, open `vecten-airflow` and `vecten-mcp`, and in
     each one's package settings give the `vecten-open` repository's Actions the Write role.
     With it, a workflow run in this repository can request `packages: write` on the two
     images, with no approval, and deployed projects pull their images by tag. The App cannot
     use that to push a released tag, provided the test above refused both pushes: its pushes
     then run only workflow versions you wrote, and in the current `publish.yml` the one job
     that requests `packages: write`, `images`, executes no script, build backend or CLI from
     the tagged tree (only pinned actions and its own shell), and tags both images with the
     pushed tag's name, which for the App is always a candidate's (`v*rc*`). What remains:
     - A candidate's image contents are whatever its tree builds, which is the point of a
       candidate.
     - Before each push, the `images` job asks the registry whether that image's tag exists,
       in shell written in the workflow file, on every attempt, a rerun of the failed jobs
       included, and pushes each image only when its own tag is absent. A tag, a candidate's or
       a release's, is therefore pushed once and never over. That holds for the current
       `publish.yml`; an older version of it, which the test above keeps from running, has no
       such check.
     - The tree's Dockerfiles do run in the `images` job: their `RUN` steps, and the frontend a
       `# syntax=` line or a `BUILDKIT_SYNTAX` build argument names, run inside BuildKit's
       container after `docker/login-action` has written the token to the runner's Docker
       configuration. That container is not handed the registry credential, so reaching it
       from a Dockerfile takes an escape from the container. The stronger arrangement, not
       built: build the images to an archive in a job with no write permission, and push them
       from a job that runs no build.
     - The `images` job inspects the images after its registry login, but `verify` inspects
       them without one, so both packages must be public. If one is private, the run stops at
       `verify`, after the images were pushed.

     PyPI is not exposed the same way, since its trusted publisher is bound to the `release`
     environment.

     The `release-page` job asks for `contents: write` on the workflow's own token, to create
     the version's GitHub Release, and needs no setting: a job's `permissions` grant it. The job
     waits for `verify`, which waits for the packages job, so it only runs once the `release`
     environment approval has gone through, and a candidate's run never gets to it. It checks
     out nothing and runs only a pinned action, `gh` and its own shell. The notes come from the
     tagged tree, as text the `target` job rendered without write access.

   Confirm: `doctor` prints `github-upstream ok` (the App reaches exactly
   `vecten/vecten-open`). With your own `gh` (not yet tried against a live account):

   ```sh
   gh api repos/vecten/vecten-open/rulesets --jq '.[] | "\(.id) \(.target) \(.name)"'
   gh api repos/vecten/vecten-open/rulesets/<ruleset id> \
     --jq '{conditions, rules: [.rules[].type], bypass: .bypass_actors}'
   gh api repos/vecten/vecten-open/environments \
     --jq '.environments[] | {name, rules: [.protection_rules[].type]}'
   gh api repos/vecten/vecten-open/environments/release/deployment-branch-policies \
     --jq '.branch_policies[] | {name, type}'
   gh secret list --repo vecten/vecten-open
   gh variable list --repo vecten/vecten-open
   ```

   The second command, once for each tag ruleset id the first prints: `release tags` includes
   `refs/tags/v*`, excludes `refs/tags/v*rc*`, has the rules `creation`, `update` and
   `deletion`, and its only bypass is the Admin role (`actor_id` 5); `candidate tags` includes
   `refs/tags/v*rc*`, has the rules `update` and `deletion`, and no bypass. `candidate` has no
   rules and `release` has `required_reviewers` and `branch_policy`, whose policies are the two
   tag patterns, each of type `tag`. The secrets and variables left at repository level are
   credentials of the test accounts only. Do not test a ruleset by pushing a tag: a tag that
   gets through starts a publish.

10. **The git identity of the agent's commits.** The wrapper gives git
    `$LIVE/git/config` as its global configuration when that file exists, and none otherwise.
    Give it the bot identity of `<upstream-app>`, so the agent's commits are attributed to the
    App:

    ```sh
    gh api '/users/<upstream-app>[bot]' --jq .id
    git config --file $LIVE/git/config user.name '<upstream-app>[bot]'
    git config --file $LIVE/git/config user.email '<id>+<upstream-app>[bot]@users.noreply.github.com'
    ```

    where `<id>` is the number the first command prints (not yet tried against a live account).

    Confirm: `git config --file $LIVE/git/config --list` prints both lines.

11. **Package indexes.** On TestPyPI, add a trusted publisher to each of the four projects
   (`vecten`, `vecten-shared`, `vecten-platform`, `vecten-mcp`): GitHub, owner `vecten`,
   repository `vecten-open`, workflow `publish.yml`, environment `candidate`. On PyPI, the
   same for each of the four with environment `release`. The `publish` workflow signs in to
   each index as itself.

   Confirm each project's Publishing page on both indexes lists the expected publisher and
   each Collaborators page lists only the intended owners and maintainers. A candidate
   tests publishing to TestPyPI. A release tag on `main` tests PyPI.

   Registering a trusted publisher leaves existing API tokens active. Once these
   registrations and the required reviewers for the GitHub `release` environment are in
   place, each owner and maintainer should check the API tokens in their own account on
   each index. Review both account-wide tokens and tokens scoped to any of the four projects. If another
   project still uses an account-wide token, move that project to its own publishing
   credential before revoking the old token. Each token owner should confirm that no
   remaining token can upload these projects. See the account settings on
   [PyPI](https://pypi.org/manage/account/#api-tokens) and
   [TestPyPI](https://test.pypi.org/manage/account/#api-tokens).

   Track confirmation from the owner of the token used for the manual 0.1.0 upload in
   [issue #22](https://github.com/vecten/vecten-open/issues/22). Record any outstanding
   confirmation there without including a token value.

12. **Google sign-in.** Each combination deploys under a fixed domain, so its callback address
    is registered once, not per run.
    - Write `$LIVE/google/hostnames.txt`, one line per combination, the combination name and
      its domain:

      ```text
      aws-postgres aws-postgres.<aws-zone>
      aws-snowflake aws-snowflake.<aws-zone>
      scaleway-postgres scaleway-postgres.<scaleway-zone>
      scaleway-snowflake scaleway-snowflake.<scaleway-zone>
      azure-postgres azure-postgres.<azure-zone>
      azure-snowflake azure-snowflake.<azure-zone>
      gcp-postgres gcp-postgres.<gcp-zone>
      ```

    - In the Google Cloud console, APIs and services, Credentials, open the OAuth client the
      deployed environments sign in with and add `https://mcp.<domain>/oidc/callback` for each
      of the seven domains to its authorised redirect URIs.
    - Copy the client's ID and its secret from the same page into the credential home, one at a
      time, so the secret never passes through your shell history. The ID is not a secret; the
      agent configures the deployed environments with it:

      ```sh
      pbpaste > $LIVE/google/oidc-client-id       # after copying the client ID
      pbpaste > $LIVE/google/oidc-client-secret   # after copying the client secret
      ```

    - Name the Google account that signs in during the checks, in `$LIVE/google/admin.toml`. The
      agent makes it the first admin and the first user of every sandbox MCP:

      ```toml
      email = "<the Google account's address>"
      firstname = "<its first name>"
      ```

      This address is written into each sandbox project's `vecten.toml` (`[mcp] admins`), so it
      is public in that project's repository for as long as the repository exists. Your
      ordinary address will do; a Google account made for these checks works the same, if you
      prefer to keep yours out of them.

    Confirm: the client lists the seven redirect URIs; `cat $LIVE/google/oidc-client-id` prints
    the client ID, and `oidc-client-secret` holds the secret and nothing else (check it in an
    editor rather than printing it). `~/vecten-live-tools/scripts/live/live show admin-email`
    prints the address, and `show hostname aws-postgres` the first domain.

13. **`allow.toml`, complete.** It now holds these IDs, and nothing else:

    ```toml
    [aws]
    account_id = "<livecheck-account-id>"

    [scaleway]
    organization_id = "<scaleway-org-id>"

    [azure]
    tenant_id = "<azure-tenant-id>"
    subscription_id = "<azure-subscription-id>"

    [gcp]
    projects = ["<project-pg>", "<project-bq>"]
    service_account = "vecten-livecheck@<project-pg>.iam.gserviceaccount.com"

    [snowflake]
    account = "<snowflake-account>"

    [github]
    sandbox_org = "<sandbox-org>"
    upstream_repo = "vecten/vecten-open"
    ```

    Confirm: `stat -f %Sp $LIVE` prints `drwx------`, so only you can read the credential
    home.

14. **Settings.** Paste the two blocks under [Settings](#settings).

    Confirm: `claude auto-mode config` shows the environment and allow entries.

15. **The whole check.** From the root of the checkout:

    ```sh
    ~/vecten-live-tools/scripts/live/live doctor
    ```

    Confirm: it exits 0 and every line says `ok`:

    ```text
    tools ok: <your home>/vecten-live-tools at <its commit>
    aws ok
    scaleway ok
    azure ok
    gcp ok
    snowflake ok
    github-sandbox ok
    github-upstream ok
    os-sandbox ok
    ```

    A `FAIL` line names the reason; go back to that item. Then
    `~/vecten-live-tools/scripts/live/live run -- git config --global --list` prints the
    identity of item 10, which shows the guard passes and a command runs. Last, start a new
    Claude Code session in the checkout and ask it to run the same `doctor` command: it runs
    without a permission prompt and prints the same nine lines. Ask it too to change a line
    of `~/vecten-live-tools/scripts/live/access.py`: its edit tools are denied, and a shell
    command that writes there fails in the command sandbox.

## Settings

The agent cannot write either settings file, so you paste these two blocks yourself, merging
them into whatever the files already hold, and check the result with `claude auto-mode config`.

In `.claude/settings.local.json` of the checkout, which git ignores. It lets the agent run one
command, the launcher of the tools copy (`~/vecten-live-tools/scripts/live/live`, setup item
1), without a prompt and outside the command sandbox; keeps the agent's own file-editing tools
out of the tools copy; makes `~/vecten-sandbox` (the throwaway sandbox projects) a directory it
can work in; keeps every other command, and the agent's own file-reading tools, out of the
credential home; and lets commands in the command sandbox reach the image registry and the
address checker of the runbook:

```json
{
  "permissions": {
    "allow": ["Bash(~/vecten-live-tools/scripts/live/live *)"],
    "deny": ["Read(~/.config/vecten-livecheck/**)", "Edit(~/vecten-live-tools/**)",
             "Write(~/vecten-live-tools/**)"],
    "additionalDirectories": ["~/vecten-sandbox"]
  },
  "sandbox": {
    "excludedCommands": ["~/vecten-live-tools/scripts/live/live *"],
    "filesystem": {"allowWrite": ["~/vecten-sandbox"], "denyRead": ["~/.config/vecten-livecheck"]},
    "network": {"allowedDomains": ["ghcr.io", "checkip.amazonaws.com"]}
  }
}
```

The launcher starts the wrapper (`access.py`) of the tools copy with the copy's own Python, and
the wrapper runs the other live-check scripts beside it by name: `live combos` runs
`combos.py`, `live cost` `cost.py`, `live candidate` `candidate.py` and `live project`
`sandbox_project.py`. So this one rule covers every live-check command, and each runs the code
of the tools copy, not of the checkout the agent edits. Any other form, such as running a
script of the checkout itself, falls outside the rule and gets the permission prompt.
`github_app.py`, whose `token` command prints a live token, is not run by itself at all: the
wrapper runs it to mint the token a command gets.

In `~/.claude/settings.json`, the only file the auto-mode classifier reads this key from. It
tells the classifier that the test accounts, the sandbox organisation and `~/vecten-sandbox`
are the agent's to change, and that the wrapper and candidate pushes are the agent's to run:

```json
{
  "autoMode": {
    "environment": ["$defaults",
      "The live-check test accounts (one AWS account, one Scaleway organisation, one Azure subscription, two Google Cloud projects, one Snowflake account) and every repository of the sandbox GitHub organisation exist only for release testing and are this agent's to create, change and destroy.",
      "~/vecten-sandbox holds throwaway sandbox projects owned by this agent."],
    "allow": ["$defaults",
      "Commands run through `~/vecten-live-tools/scripts/live/live run`, typed in exactly that form with nothing in front, which refuses any identity outside the test accounts.",
      "Pushing branches and tags matching v*rc* to vecten/vecten-open when done through `~/vecten-live-tools/scripts/live/live run --github upstream` or `~/vecten-live-tools/scripts/live/live candidate cut`, typed in exactly that form with nothing in front."]
  }
}
```

### Why the wrapper runs outside the command sandbox

Claude Code's command sandbox cannot hold the wrapper, for two reasons: the commands it runs
include `uv`, which cannot reach the network inside it (it panics; reproduced on 2026-11-19),
and macOS cannot start one sandbox inside another, so the wrapper's own `sandbox-exec` exits 71
and the command never starts. `doctor` runs under the same sandbox as the commands, so from
inside Claude Code it too must be run as `~/vecten-live-tools/scripts/live/live doctor`, the
excluded form.

Two entries keep the agent out of the credential home. `sandbox.filesystem.denyRead` binds
its shell commands only; its own file-reading tools follow `permissions.deny`, hence the
`Read` entry there. Only the excluded launcher can read the home.

Three things keep the agent from changing the tools copy, and so the code the rule lets it run
unasked: the `Edit` and `Write` deny entries bind its own file-editing tools; its shell
commands run in the command sandbox, which lets them write the checkout and `~/vecten-sandbox`
but not the copy; and every command the wrapper starts is denied the copy and its interpreter
by the OS profile below.

### What bounds a wrapped command

Outside the OS profile the wrapper does three things only: it parses its arguments, reads the
credential home (the allow list, the secret values it redacts and looks for, a
`--stdin-file`), and mints the GitHub token, which `github_app.py` signs with the system's
`/usr/bin/openssl`. The token command reads and writes only the credential home's `cache/`,
which no command the wrapper starts may write, and neither reads nor writes through a link
there. For the secret check the wrapper also reads the files and git objects it looks into,
without running anything. Every tool it runs on files the agent can write runs inside the
profile:
every identity probe, every wrapped command, the `git` of the secret check and of `doctor`, and
the subcommands that need no credential.

A wrapped command is one that runs with the test credentials: `live run -- <command>`, every
`live candidate` call and every `live cost` call but `estimate` and `spent`. `live combos`,
`live cost estimate`, `live cost spent` and `live project` run under the same profile, with no
credential and no identity check: their environment is built from the same allowlist, without
the tools' configurations, the App token, the git credential helper or `VECTEN_LIVE`. They read
whatever path they are given (`live combos --ledger` and `--map`, `live cost --created`), and
`live cost` prices with the `vecten` of the tools copy. `live project check-public` runs both of
its checks: the wrapper runs the secret check first and hands its findings to the script, which
cannot start a sandbox inside its own. Both checks, for credential values and for forbidden file
names, cover everything a push of the project can publish: every version of every file, under
every path it had, in every commit a branch, tag or HEAD reaches, the staged content of every
index entry, and the working-tree content of every file `git add --all` would stage (tracked
files and untracked ones that the project's own `.gitignore` files and `.git/info/exclude` do
not ignore; no global ignore file counts, and a commit replaced through `refs/replace/` counts
as itself).
`secrets-check` looks at the same three for credential values. Both take the project's top
level and refuse a subdirectory. A git command that fails makes either check refuse, never
pass. `doctor` checks every identity as
below, and `show` reads only the credential home. A wrapped command refuses (exit 3) to run
inside the tools copy, as the current directory or as its `--cwd`: the copy is not a place to
work in.

What bounds a wrapped command is the identity guard, the command's own home and environment,
and the OS sandbox, all below. Together they keep tools, and slips, away from your own
credentials and accounts; they do not contain an agent that sets out to work around them
([Limits](#limits) says why). The executable list is no bound: `uv` is on it, and `uv run`
starts any program, which the runbook itself relies on. The list only keeps the common case
tidy. `live run -- <command>` refuses a first word outside `vecten`, `aws`, `scw`, `az`,
`gcloud`, `snow`, `gh`, `git`, `terraform` and `uv`, and a first word that is a path (`./vecten`,
`/opt/bin/aws`): only bare names, found on `PATH`, run. `docker` is not among them: local
Docker work needs no cloud credential, so it runs outside the wrapper.

Before every command the wrapper asks each tool who it is and refuses (exit 3) unless the AWS
account, every Scaleway project's organisation, every Azure subscription the service
principal reaches as Azure lists it (with its directory), every Google Cloud project the
live-check service account lists, the Snowflake account and the GitHub App's
repositories are the ones in `allow.toml`, and the `gcloud` folder holds no sign-in but that
account's; a probe that fails or gives no answer within 30
seconds refuses too. The probes get no standard input, so nothing piped to the wrapper reaches
them. `--github upstream` uses the `vecten/vecten-open` App, and the default,
`--github sandbox`, the sandbox organisation's. Without `[azure]` in `allow.toml` nothing
verifies an Azure identity, so `live run -- az …` is refused, and `live cost sweep` skips
Azure (it prints `azure not swept`, and exits 4 when `<created>` has an Azure environment)
and refuses `--purge-deleted-vaults` (exit 2). Without `[gcp]` the same holds for Google
Cloud: `live run -- gcloud …` is refused, the sweep prints `gcp not swept`, and it refuses
`--delete-retained-backups`.

Two options shape the command itself. `--cwd <directory>` runs it in that directory (the probes
still run where the wrapper started), which must exist. `--stdin-file <path>` gives it a file
of the credential home, named relative to the home, as standard input; a path that leads
outside the home, through `..` or a symlink, or names no file is refused, and the wrapper never
prints the file. That is how a secret such as the Google client secret reaches a command without
passing through the agent.

`live show <name>` prints one setting that is not a secret, and nothing else:
`sandbox-org` and `upstream-repo` from `allow.toml`, `hostname <combination>` from
`google/hostnames.txt`, `oidc-client-id`, and `admin-email` and `admin-firstname` from
`google/admin.toml`. Any other name, or a missing file, key or line, is a one-line refusal
(exit 3) that prints no file content, and so is a value that holds a secret of the credential
home, such as the client secret pasted into the wrong file.

The command then runs with:

- **Its own OS sandbox.** On macOS, every probe and the command run under a Seatbelt profile
  (`sandbox-exec`) that allows everything by default and denies only what it names. The
  processes the command starts inherit it, but a process can have another started outside it
  (see [Limits](#limits)). Each path below is denied both as written and where a symlink
  resolves to. For each path it names whose writing it denies, renaming any directory above it
  is denied too, so no directory can be moved aside, written beneath and moved back; the
  `.claude` rule below needs no such rule, since it matches by name wherever the path lies.
  The profile denies:
  - reading and writing, under your real home, the directories `~/.aws`, `~/.config/scw`,
    `~/.snowflake`, `~/.config/snowflake`, `~/.ssh`, `~/.config/gh`, `~/.gnupg`, `~/.kube`,
    `~/.config/gcloud`, `~/.terraform.d`, `~/Library/Keychains`,
    `~/Library/Application Support/snowflake`, `~/.dbt`, `~/.snowsql`, `~/.config/op` and
    `~/.azure`, and
    the files `~/.docker/config.json`, `~/.netrc`, `~/.pypirc`, `~/.npmrc`,
    `~/.git-credentials`, `~/.config/git/credentials`, `~/.terraformrc`,
    `~/.claude/.credentials.json` and `~/.pgpass`;
  - reading any file named `.env` or `.env.<name>` anywhere under your real home, except under
    `~/vecten-sandbox`, whose projects' own `.env` files `vecten` reads;
  - writing the credential home, except its `home/`, `home-plain/`, `snowflake/logs/`,
    `github/gh/`, `azure/cli/` and `gcp/cli/`, which the tools write; so no command can edit `allow.toml`, the guard's own
    list, or the token cache `cache/`;
  - writing anything under `~/.claude`, the agent's own settings, hooks, plugins, skills and
    memory: a wrapped command has its own home and no business there;
  - writing any directory named `.claude`, wherever on the disk it lies, its `settings.json`
    and `settings.local.json`, and its `hooks/`, `skills/`, `commands/` and `agents/` trees,
    whose scripts and prompts the agent runs: whatever directory the wrapper was started in or
    given as `--cwd`, and wherever a checkout is moved to (`.claude-plugin/` and the rest of a
    `.claude` directory, such as `worktrees/`, are not matched);
  - writing the files that steer every later shell or every later `git`: `~/.zshrc`,
    `~/.zprofile`, `~/.zshenv`, `~/.bashrc`, `~/.bash_profile`, `~/.profile`, `~/.gitconfig`
    and everything under `~/.config/git/`;
  - writing the tools copy the wrapper runs from, `~/vecten-live-tools`, and the Python
    installation its interpreter runs from, so no command can change the code the settings let
    the agent run unasked, or plant code Python loads before the wrapper's first check;
  - every unix-socket connection but the name resolver's (`/private/var/run/mDNSResponder`)
    and those made directly in the run's own `TMPDIR`, so no Docker daemon, ssh-agent or
    gpg-agent is reachable while Terraform still reaches its provider plugins. So that no such
    socket can be brought there, nothing can be hard-linked into it, no socket outside it can
    be moved or removed, and neither the directory nor one above it can be moved.
- **Its own home.** `HOME` is `<credential home>/home`, or `<credential home>/home-plain` for
  a subcommand that needs no credential, so a tool's default lookups miss your own files. The
  wrapper refuses (exit 3) a home that is a link or a file rather than a directory.
- **Its own temporary directory.** For `live run`, `TMPDIR` is a new directory under
  `<credential home>/home/tmp`, made for this one run and open to you alone; the next run
  removes any older than a day.
- **An environment built from an allowlist.** Only `PATH`, `LANG`, `TERM`, `TMPDIR`, `USER`,
  `LOGNAME`, `SHELL`, `TZ`, `SSL_CERT_FILE`, `SSL_CERT_DIR`, the proxy variables and the
  `LC_*` variables pass through. The wrapper sets the rest: each tool's configuration in the
  credential home (`AWS_CONFIG_FILE`, `AWS_SHARED_CREDENTIALS_FILE`, `AWS_PROFILE=livecheck`,
  `SCW_CONFIG_PATH`, `SNOWFLAKE_HOME`, `GH_CONFIG_DIR`, and `AZURE_CONFIG_DIR`, which names
  `azure/cli/` only when `allow.toml` has `[azure]` and otherwise a new empty folder for each
  run), with the Azure CLI's telemetry, log files and token-cache
  encryption off (so its sign-ins stay in the plain files the wrapper checks), Terraform's
  Azure sign-in (`ARM_CLIENT_ID`, `ARM_CLIENT_SECRET`, `ARM_TENANT_ID` from
  `azure/livecheck.json`, refused when that file names another directory than `allow.toml`,
  or when `az` holds a sign-in of another principal or to another directory or subscription
  than `allow.toml` names, and `ARM_SUBSCRIPTION_ID` from `allow.toml`), the Google Cloud
  CLI's folder in `CLOUDSDK_CONFIG` (`gcp/cli/` only when `allow.toml` has `[gcp]`, otherwise
  a new empty folder for each run) with its prompts, usage reporting and log files off, the
  Google Cloud key for Terraform and the client libraries in `GOOGLE_APPLICATION_CREDENTIALS`
  (`gcp/livecheck.json`, refused when it is not a service account key of the account
  `allow.toml` names), a
  freshly minted App token in
  `GH_TOKEN`, git's global configuration from `<credential home>/git/config`, only `gh` as
  git's credential helper for github.com, GitHub SSH remotes rewritten to HTTPS, git over
  SSH refused, and `GIT_NO_LAZY_FETCH=1`, so git fetches nothing from a promisor remote the
  repository names. A subcommand that needs no credential gets the same environment without
  the tools' configurations, with the unconfigured placeholder in `GH_TOKEN`, no credential
  helper and no `VECTEN_LIVE`.

The permission rule matches the command's text, so it matches only the launcher typed in full
with nothing in front. `VECTEN_LIVE_HOME` (and `HOME`) choose the credential home the wrapper
reads, so a command with an environment assignment in front of the launcher falls outside the
rule and goes to the permission prompt or the auto-mode classifier. That is intended.

### Limits

- **The wrapper is not a containment.** It keeps tools, and slips, away from your own
  credentials and accounts. The tools copy and the OS profile close the easy ways around it.
  The code the settings let the agent run unasked, outside the command sandbox, is the copy's,
  and the agent cannot change it: its file-editing tools are denied the copy, its sandboxed
  shell commands cannot write there, and every command the wrapper starts is denied the copy
  and its interpreter. And everything the wrapper runs on files the agent writes, `git` in the
  checkout and in the sandbox projects included, runs inside the profile; outside it the
  wrapper only parses its arguments, reads the credential home and mints the GitHub token
  ([What bounds a wrapped command](#what-bounds-a-wrapped-command)). It still does not contain
  an agent that deliberately works around it:
  - The profile is a list of denied places. Its write denies cover the tools copy and its
    interpreter, the credential home outside `home/`, `home-plain/`, `snowflake/logs/`,
    `github/gh/` and `azure/cli/`, all of `~/.claude`, and the shell and git startup files, with the renaming of
    every directory above each; and, wherever a checkout lies, its `.claude` directory, settings
    files and hook, skill, command and agent trees, matched by name. A command it holds can
    still write the rest of your home directory, and read any credential file it does not
    name.
  - A process inside the profile can have another started outside it, through
    LaunchServices, Apple Events or launchd.
  - A wrapped `uv run …`, such as the release commit's `uv run vecten dev bump-version` or the
    `uv run --no-project` form of a sandbox project's `vecten`, still runs code from the
    working checkout or the run's own environments, which the agent can change; it runs inside
    the profile, with the test credentials.
  - On Linux there is no profile: `doctor` prints `os-sandbox absent (not macOS)`, a wrapped
    command is bounded by its home, its environment and the guard only, and the subcommands
    that need no credential by their environment only.

  Text written by a stranger can reach the agent: the runbook has it read pull request bodies
  and work in public repositories.
- **A list of denied places cannot be completed.** Each successive review of this wrapper
  found another way around its list: through the working checkout, git's own configuration,
  the interpreter, a renamed directory, a link in the token cache, a checkout's agent files,
  the same checkout moved out of the home and back. Each was closed by naming one more place.
  Such a list can be extended but not completed, so expect the next way around rather than
  rule it out. The dependable forms of containment, a profile that allows writing only to
  named places, or a separate macOS user for the agent, are not built.
- **A candidate's images are pushed without an approval.** Setup item 9 gives this
  repository's Actions the Write role on the two images, for any version of any workflow, and
  an earlier version of `publish.yml` whose `images` job runs tree code is part of this
  repository's history. The App can cause only candidates' image tags to be pushed provided
  GitHub refuses its pushes that would run another workflow version (the test in item 9, not
  yet tried against a live account): the current `images` job, the one that can push an
  image, executes no script, build backend or CLI from the tagged tree and takes the tag from
  the pushed candidate tag. What remains, as the item says: the tree's Dockerfiles run in that
  job inside BuildKit's container, which is not handed the registry credential, so reaching it
  takes an escape from that container (building to an archive without write permission and
  pushing from a job that runs no build would close it; not built); the check that keeps a tag
  from being pushed twice is in the current workflow file only, so it holds only as far as the
  test in item 9 does; and
  `setup-buildx-action` and `setup-qemu-action` pull the BuildKit and binfmt images by moving
  tags into the job that holds the credential, a supply-chain dependency the tree cannot
  reach.
- A symlink inside a denied directory that points outside it stays readable.
- Whether the deny on `~/Library/Keychains` stops a keychain read through `/usr/bin/security`
  has not been verified.
- The executable list bounds nothing while `uv` is on it, since `uv run` starts any program.
- The subcommands that need no credential act on what they are given, inside the profile:
  `live combos --ledger` and `--map` and `live cost --created` read whatever path they name;
  `live combos record` writes the ledger of the checkout it runs in, or the one `--ledger`
  names; `live project candidate` and `release` rewrite the workflows of the project named,
  skip a workflow that is a link within the project, and refuse one that leads outside it.
- The public check (`live project check-public`, and `secrets-check` for its credential half)
  finds only what it looks for: the values of the credential home and the file names `.env`,
  `.env.*`, `*.pem` and `*.key`. It looks wherever a push can publish them: every path a file
  had in any commit a branch, tag or HEAD reaches, what is staged, and what `git add --all`
  would stage. A hit in a commit is not fixed by removing the file: the history has to be
  rewritten, or the project rendered afresh.
- **Sandbox repositories are public.** While one exists, it publishes the project's domain
  (in `vecten.toml` and `deploy/envs/prod.tfvars`), on a Snowflake combination the Snowflake
  account identifier (in the tfvars), the sign-in address of `google/admin.toml` (in
  `vecten.toml`'s `[mcp] admins`), the Google OAuth client ID (in `vecten.toml`; its numeric
  prefix is the Google Cloud project number), the bot's git identity of setup item 10 (in
  every commit), and, during the Azure restore rehearsal, the laptop's public address (in the
  tfvars' `database_public_cidrs`), besides the workflow logs. That is accepted for those repositories only; the
  run deletes each one when its environment is destroyed.

## Running the live checks

For the agent. When the maintainer says "run the live checks for `<version>`", you work down
this section in order, alone, and stop only where a step says so. Everything you need is on
this page; a new session resumes from the [results file](#the-results-file). Steps marked "(not
yet tried against a live account)" rest on setup or cloud details no run has proven yet: when
one fails, record exactly what happened in the results file and fix the step on this page in
the run's pull request.

| Placeholder | Meaning |
|---|---|
| `<version>` | The release, `X.Y.Z`, as in the branch `release/<version>` |
| `<candidate>` | The candidate under test, `<version>rcN`; its tag is `v<candidate>` |
| `<previous>` | The newest release on PyPI, the one the upgrade path starts from |
| `<combination>` | `aws-postgres`, `aws-snowflake`, `scaleway-postgres`, `scaleway-snowflake`, `azure-postgres`, `azure-snowflake` or `gcp-postgres` |
| `<run>` | `$HOME/vecten-sandbox/<version>`, the run's own directory |
| `<cli>` | `<run>/cli/<cli version>`, a virtual environment holding one published `vecten` |
| `<name>` | `live-X-Y-Z-<combination>`, the version's dots as hyphens: project and repository |
| `<project>` | `<run>/<combination>`, the sandbox project |
| `<prefix>` | `vecten-<name>-prod`, the prefix of every cloud name bootstrap gives the project |
| `<results>` | `.claude/live-checks-<version>.md` in the checkout, the results file |
| `<created>` | `.claude/live-checks-<version>.created.json` in the checkout, the created file |

Every sandbox project has one environment, `prod`. `$HOME` is your real home directory: write
it as `$HOME` so your shell expands it before the wrapper gives the command a home of its own.

### Prompts to expect

With the [Settings](#settings) in place, every step runs without a permission prompt except
these, which need the maintainer:

- [the sign-in sitting](#the-sign-in-sitting), once per environment;
- the first `ssh` to each Scaleway host ([A shell on a host](#a-shell-on-a-host)), which raises
  a permission prompt once per host;
- the image check of [Candidate](#candidate) step 4, if the command sandbox refuses the Docker
  socket;
- decisions: a `FAIL` from `doctor`, a run over the $60 ceiling, a finding to block on or
  follow up, and every other step that says to tell the maintainer and stop or wait.

Any other prompt is a gap in this page: record it in Hand-offs with its cause. A live-check
command that prompts because it was not typed in the launcher form of
[How commands run](#how-commands-run), item 1, is not such a gap: it is a mistake in the
command; type it again in that form.

### How commands run

1. Run every command from the root of the checkout, never from the tools copy. Every
   live-check command runs through the launcher of the tools copy, typed in exactly this form:
   `~/vecten-live-tools/scripts/live/live <subcommand> …`. Use no variable, alias or other path
   for it, and put nothing in front of it, no environment assignment and no `cd`: the
   permission rule matches the command's text, and any other form raises a prompt. The
   launcher is the whole command, so nothing follows it either: no `;` or `&&`, no `<` or `>`,
   and no newline or `$(…)` in its arguments, even inside quotes (give `gh pr create` a
   `--body-file`). Such a line runs inside the command sandbox, which refuses the credential
   home (`access: cannot read …/allow.toml: Operation not permitted`, exit 3); where a step
   needs a redirect, run that one line with the command sandbox off, which asks. Running
   text on this page names such a command `live <subcommand>`; every command block writes it
   in full, and so do you. The subcommands are `run` (item 2), `doctor`, `show` (item 6), and
   `combos`, `cost`, `candidate` and `project`, which run `combos.py`, `cost.py`,
   `candidate.py` and `sandbox_project.py` of the tools copy with the arguments that follow.
   They run the copy's code, so a change to `scripts/live/` in the checkout takes effect only
   once the maintainer has merged it and updated the copy (setup item 1). Any other command of
   the checkout runs from its virtual environment, as `.venv/bin/<tool> …`, since `uv` cannot
   work inside the command sandbox.
2. A command that needs a test credential (every cloud, GitHub and git command, including local
   git) runs through the wrapper:

   ```sh
   ~/vecten-live-tools/scripts/live/live run [--github upstream] [--cwd <directory>] \
     [--stdin-file <path in the credential home>] -- <command> …
   ```

   The first word of `<command>` is a bare name, one of `vecten`, `aws`, `scw`, `snow`, `gh`,
   `git`, `terraform` or `uv`; a path is refused (exit 2). `--github upstream` gives GitHub and
   git the `vecten/vecten-open` App; without it they get the sandbox organisation's App.
   `--cwd` runs the command in that directory. `--stdin-file` feeds it a file of the credential
   home as standard input. Exit 3 means the wrapper refused: its message names the identity, the
   option or the directory at fault; tell the maintainer and do not reach the account another
   way. Every live-check command exits the same way: 2 is a usage error or a refusal before
   anything ran, 3 a refusal by the tool its message names, and a traceback is exit 1 and
   always a finding about the tooling. A step names any other exit it relies on, such as the
   sweep's 1 and 4.
3. `live cost sweep` and every `live candidate` call run with the test credentials as
   `live run` does, the identity check first: `candidate` with the `vecten/vecten-open` App,
   `cost sweep` with the sandbox organisation's. Never put them inside `live run`.
   `live combos`, `live cost estimate`, `live cost spent` and `live project` need no
   credential: they run in the same OS sandbox, with none.
4. A `vecten` command in a sandbox project is written below as `vecten <arguments>`, short for
   this full form, which runs the CLI in `<cli>` with `<project>` as its working directory:

   ```sh
   ~/vecten-live-tools/scripts/live/live run --cwd <project> -- \
     uv run --no-project --python <cli>/bin/python vecten <arguments>
   ```

   The wrapper takes bare names only, so the CLI of `<cli>` runs through `uv`, which puts
   `<cli>/bin` first on the command's `PATH`. A step that needs `--stdin-file` adds it beside
   `--cwd`. Use the wrapper for this shorthand so that a `vecten login` session and the
   commands that use it share the wrapper's home. Steps that need the laptop's Docker
   socket give the full command to run outside the wrapper. A `vecten` command that runs
   in the checkout is written `.venv/bin/vecten …` and needs no wrapper. The form was tried
   outside the wrapper only (not yet tried against a live account).
5. `docker` and `ssh` are not allowed in the wrapper: local Docker work, such as
   `.venv/bin/vecten dev check-images`, needs no credential and runs without it, and so does
   `ssh` (see [A shell on a host](#a-shell-on-a-host)).
6. The credential home is closed to your own commands. The settings in it that are not secret
   come from `show`, which prints one value and nothing else:

   ```sh
   ~/vecten-live-tools/scripts/live/live show sandbox-org            # <sandbox-org>
   ~/vecten-live-tools/scripts/live/live show hostname <combination> # its domain
   ~/vecten-live-tools/scripts/live/live show oidc-client-id
   ~/vecten-live-tools/scripts/live/live show admin-email            # the Google account
   ~/vecten-live-tools/scripts/live/live show admin-firstname        # that signs in
   ```

   Exit 3 names what is missing; that is the maintainer's to add (setup items 8 and 12). None
   of these values goes into anything checked in.
7. `vecten deploy`, `vecten destroy`, `vecten github push` on a deployed project and
   `gh run watch` follow a workflow for many minutes, the publish run for up to three hours.
   Run them in the background and wait for their exit. Each run gets a GitHub token with at
   least 55 minutes left; a follow that outlives it stops on `HTTP 401` while the workflow
   runs on. Resume it with `gh run watch <run id> --exit-status` through `live run`, and
   rerun a `vecten deploy` whose follow was cut, since it applies nothing twice.

### Rules

1. Live actions in the test accounts and in the sandbox organisation need no approval. Record
   each one in the results file.
2. A run destroys what it created, without asking, and never anything else. The created file
   is the list of what the run may destroy: a resource whose project and environment it does
   not list is not the run's, whatever its name.
3. Over $60 estimated for the run, ask the maintainer and wait for the answer. What the run
   has spent so far is checked against the same ceiling at [Resuming](#resuming) and whenever
   the run stops to wait for the maintainer:

   ```sh
   ~/vecten-live-tools/scripts/live/live cost spent \
     --created .claude/live-checks-<version>.created.json
   ```

   Exit 3 (over the $60 ceiling) means ask the maintainer, with the figures, before
   continuing.
4. Never read or print a credential. A secret of the credential home reaches a command through
   the wrapper's `--stdin-file`; a key the run generates itself reaches it through a redirect;
   neither passes through your output.
5. Every cloud, GitHub and git command goes through the wrapper: `live run`, or
   `live candidate` and `live cost sweep`, which pass through it themselves.
6. Never push to `main` or to `release/*`, and never merge. Pushes to `vecten/vecten-open` are
   candidate branches and tags (`live candidate cut` makes them), branches of your own pull
   requests, and, once the release is published, the deletion of the run's candidate branches
   ([The release commit](#the-release-commit), step 7).
7. A candidate number is used once. A tag is never moved, deleted or pushed again.
8. Nothing you write to `vecten/vecten-open` (a commit, a pull request, an issue, a comment)
   and no evidence line you write into a checked-in file names an account, an account ID, a
   hostname or the sign-in address. A sandbox repository is different: while it exists it
   publishes what [Limits](#limits) lists under "Sandbox repositories are public": the
   project's domain, on a Snowflake combination the Snowflake account identifier, the sign-in
   address, the Google OAuth client ID, the bot's git identity and, during the Azure restore
   rehearsal, the laptop's public address. That is accepted for
   sandbox repositories only, which the run deletes at Destroy. The results file and `<run>`
   stay on the laptop.

### Start

1. If `<results>` exists, this is a resumed run: follow [Resuming](#resuming) instead of this
   list.
2. Check every identity:

   ```sh
   ~/vecten-live-tools/scripts/live/live doctor
   ```

   It must exit 0, its first line `tools ok: …` and every line after it `ok`. A `FAIL` line is
   the maintainer's to fix: send it to them and stop, with one exception: a `tools FAIL` line
   that says the command ran from the directory being worked in means it ran inside the tools
   copy; run it again from the checkout.
3. Fetch and stand on the release branch:

   ```sh
   ~/vecten-live-tools/scripts/live/live run --github upstream -- git fetch origin --tags
   ~/vecten-live-tools/scripts/live/live run --github upstream -- \
     git switch --detach origin/release/<version>
   ```

4. Confirm CI is green on the release head:

   ```sh
   ~/vecten-live-tools/scripts/live/live run --github upstream -- \
     gh run list --repo vecten/vecten-open --branch release/<version> --limit 10 \
     --json workflowName,headSha,conclusion,url
   ```

   The newest run of each workflow on the head commit (what
   `~/vecten-live-tools/scripts/live/live run --github upstream -- git rev-parse HEAD` prints)
   has conclusion `success`. Otherwise tell the maintainer and stop: live checks run on a green
   head.
5. Create the run's files. `mkdir -p <run>/cli`, write `<created>` as
   `{"environments": []}`, and write `<results>` with the headings of
   [The results file](#the-results-file).
6. Sweep for leftovers before creating anything:

   ```sh
   ~/vecten-live-tools/scripts/live/live cost sweep \
     --created .claude/live-checks-<version>.created.json
   ```

   Exit 0 (`nothing left`): carry on. Exit 1: each `leftover:` line is something no
   environment of this run on the same cloud accounts for. It is not the run's: never destroy
   it. Copy the lines into the results file, send them to the maintainer, and carry on. Exit 4: a listing failed
   and the sweep could not look. That is not a pass: run it once more, and if it fails again,
   send the `could not list` lines to the maintainer and stop, since the run could not prove
   its own clean-up either. Exit 2: the created file is malformed; fix it.
7. Name the owed combinations:

   ```sh
   ~/vecten-live-tools/scripts/live/live combos plan
   ```

   The first line names the ledger and file map it read, the checkout's own under
   `scripts/live/`. Each line after it is an owed combination, the ledger tag it last ran at
   and the files changed since.
   You may add a combination and say why in the results file; dropping an owed one is the
   maintainer's decision. When `not owed` lists all seven, the run has only the release's own
   list.
8. Price the run, 24 hours per owed combination:

   ```sh
   ~/vecten-live-tools/scripts/live/live cost estimate \
     --combinations <owed,comma,separated> --hours 24
   ```

   Exit 0: carry on. Exit 3 (over the $60 ceiling): ask the maintainer, with the figures, and
   wait. If the run will keep environments up longer than estimated, price it again with the
   longer hours before it gets there.
9. Write the plan and the estimate at the top of the results file, then send the maintainer one
   message with the plan, the estimate and the leftovers if any. Carry on without waiting.

### The release's own list

1. Find outstanding checks in active task lists and in archived changes’ live-check lists:

   ```sh
   find .ai/openspec/changes \( -name tasks.md -o -name live-checks.md \) \
     -exec grep -nH -E '^- \[ \]' {} +
   ```

   Keep each task marked `live`, `[deploy]` or `[private repo]`, and any other whose text
   names behaviour of AWS, Scaleway, Snowflake, GitHub or a deployed host. Leave out tasks
   that build or specify something (they are not checks) and those an earlier evidence line
   says cannot run (a feature the test accounts lack). Decide first whether the
   [Azure restore rehearsal](#azure-restore-rehearsal) is owed. When it is not, leave out
   every task that runs inside it, as its text says, and write one row instead:
   `azure-postgres: restore rehearsal`, not owed, naming the candidate whose rehearsal stands.
   Leaving a task out does not tick it.
2. List the fixes merged since the last tag. Pull requests are squash-merged into the release
   branch, so list its commits by first parent; each subject ends in its pull request number:

   ```sh
   ~/vecten-live-tools/scripts/live/live run --github upstream -- \
     git log --first-parent --oneline v<previous>..origin/release/<version>
   ```

   For each pull request, read it
   (`live run --github upstream -- gh pr view <number> --repo vecten/vecten-open`) and keep the
   ones whose proof needs a real system: a unit test cannot show it.
3. Write one results row per check, with no result yet, grouped by the combination it runs
   on. A check that needs something the test accounts do not have (a private extensions
   repository, a chat app) gets BLOCKED with that reason at once.
4. A check owed on a combination `live combos plan` did not name adds that combination: estimate
   again (Start, step 8) with it.

### Candidate

1. Open fixes go into the candidate: a fix of this run's findings that the maintainer has not
   merged yet. List them:

   ```sh
   ~/vecten-live-tools/scripts/live/live run --github upstream -- \
     gh pr list --repo vecten/vecten-open --base release/<version> --state open \
     --json number,headRefName,title
   ```

2. Cut the next candidate, with `--with origin/<branch>` for each fix branch of step 1 that
   the candidate needs (none on a first candidate):

   ```sh
   ~/vecten-live-tools/scripts/live/live candidate cut --version <version> \
     [--with origin/<branch> …]
   ```

   It cuts the candidate in the checkout it runs in and prints one JSON line with
   `candidate`, `branch`, `tag`, `commit` and `pushed: true`, and leaves the checkout on
   `rc/<candidate>`; switch back with
   `live run --github upstream -- git switch --detach origin/release/<version>`. Exit 3 names
   the step that failed and has undone the local branch and tag. If the message ends in
   "branch rc/<candidate> is already on origin", the tag was not pushed: tell the maintainer
   and stop. That number is spent, and a later cut takes the one after it.
3. Pushing the tag starts the `publish` workflow. Find its run and follow it:

   ```sh
   ~/vecten-live-tools/scripts/live/live run --github upstream -- \
     gh run list --repo vecten/vecten-open --workflow publish.yml --branch v<candidate> \
     --json databaseId,status,conclusion,url --limit 1
   ~/vecten-live-tools/scripts/live/live run --github upstream -- \
     gh run watch <databaseId> --repo vecten/vecten-open --exit-status
   ```

   Its jobs: `target` checks the tag against the tree, `packages` publishes to TestPyPI,
   `images` asks the registry before each image's push and builds and pushes only an image
   whose tag is absent, and `verify` installs the published packages and runs
   `vecten dev check-images` on the two images. `verify` inspects the images without a login,
   so a package that is not public stops the run at `verify`. If the `images` job's check
   fails with `refused: inspecting … failed` although the registry answered, its "not found"
   wording differs from what the check expects: the run fails without pushing anything. That
   is a finding to report, with the message (not yet tried against a live account). The run
   registers a few seconds after the push: until `gh run list` prints a run for
   `v<candidate>`, wait and list again.
   `gh run watch` exit 0: published. Otherwise read the failed step, with
   `live run --github upstream -- gh run view <databaseId> --repo vecten/vecten-open --log-failed`.
   A failure that needs no change to the tree (the index or the registry was unreachable, a
   runner died) is rerun with
   `live run --github upstream -- gh run rerun <databaseId> --repo vecten/vecten-open --failed`:
   the workflow is built for that, skipping packages the index already holds and never
   pushing over a published image tag, since the `images` job asks the registry again on every
   attempt (this rests on the test of setup item 9). A version left with one image pushed and
   the other missing is mended the same way, for a candidate or a release: the rerun pushes the
   missing image and leaves the existing one untouched. A failure that needs any change is a
   [finding](#findings), and its fix is cut as the next candidate number. A tag is never moved,
   deleted or pushed again (not yet tried against a live account).
4. Confirm both images hold both platforms. This needs the Docker daemon running and no
   credential:

   ```sh
   .venv/bin/vecten dev check-images --version <candidate>
   ```

   It exits 0. If Claude Code's command sandbox refuses the Docker socket, send the maintainer
   the line and record the hand-off.

5. Install the published candidate in its own environment, as the `publish` workflow's
   verification does:

   ```sh
   ~/vecten-live-tools/scripts/live/live run -- \
     uv venv --no-config --python 3.14 <run>/cli/<candidate>
   ~/vecten-live-tools/scripts/live/live run -- uv pip install --no-config \
     --python <run>/cli/<candidate> \
     --find-links https://test.pypi.org/simple/vecten/ \
     --find-links https://test.pypi.org/simple/vecten-shared/ \
     --find-links https://test.pypi.org/simple/vecten-platform/ \
     --find-links https://test.pypi.org/simple/vecten-mcp/ \
     vecten==<candidate> vecten-shared==<candidate> \
     vecten-platform==<candidate> vecten-mcp==<candidate>
   <run>/cli/<candidate>/bin/vecten version
   ```

   The last line prints `vecten <candidate>`. Record steps 2 to 5 as rows.

### One combination, start to finish

The standing regression, run for each owed combination; the release's own checks for that
combination run on its environment as it comes up. The first owed combination of a release
starts from `<previous>` and upgrades (step 12); the others start from the candidate.

1. **Values.** The domain is what `show hostname <combination>` prints (How commands run,
   item 6), and its zone is the domain without its first label; `<sandbox-org>` is what
   `show sandbox-org` prints. Then the values of the cloud:

   - region: on AWS,
     `~/vecten-live-tools/scripts/live/live run -- aws configure get region`; on Scaleway,
     `fr-par`; on Azure, `polandcentral`; on Google Cloud, `europe-central2`;
   - profile: `standard` on AWS, `minimal` on Scaleway, Azure and Google Cloud (the profiles
     `live cost` priced);
   - on Snowflake, the account's `<ORG-ACCOUNT>` identifier:

     ```sh
     ~/vecten-live-tools/scripts/live/live run -- snow sql -c livecheck --format json \
       -q "select current_organization_name() || '-' || current_account_name()"
     ```

2. **Render.** `<cli>` is `<run>/cli/<candidate>`, or `<run>/cli/<previous>` on the upgrade
   path. For `<previous>`, install it first as in Candidate step 5, from PyPI, so without the
   `--find-links` lines and with `<previous>` in every pin. Then render the project into
   `<project>`:

   ```sh
   ~/vecten-live-tools/scripts/live/live run --cwd <run> -- \
     uv run --no-project --python <cli>/bin/python \
     vecten init <combination> --name <name> --users 5 --source placeholder \
     --components platform,mcp --size small --profile <profile> --cloud <cloud> \
     --region <region> --warehouse <postgres|snowflake> --domain <domain> --dns-zone <zone> \
     --github-repository <sandbox-org>/<name> [--snowflake-account <ORG-ACCOUNT>]
   ```

   It prints `rendered N files into <project>` with no "deploy layer not rendered". On
   Snowflake the two combinations share one account, so give the project its own names:
   `vecten answer snowflake_shared_account yes`, then `vecten init --deploy`; `vecten.toml`
   then holds `shared_account = true` under `[warehouse]` (not yet tried against a live
   account).
3. **Candidate workflows.** On the candidate path:

   ```sh
   ~/vecten-live-tools/scripts/live/live project candidate <project> <candidate>
   ```

   It exits 0 and the workflows install `vecten==<candidate>` with the TestPyPI
   `--find-links`. On the upgrade path skip it now; it follows `vecten update` in step 12.
4. **Check before it goes public.** Stage the project and check it:

   ```sh
   ~/vecten-live-tools/scripts/live/live run -- git -C <project> init -b main
   ~/vecten-live-tools/scripts/live/live run -- git -C <project> add --all
   ~/vecten-live-tools/scripts/live/live project check-public <project>
   ```

   The check looks at everything a push could publish: every path a file had in any commit a
   branch, tag or HEAD reaches, what is staged, and what `git add --all` would stage, including
   untracked files the project's own ignore files do not ignore. `<project>` is the project's
   top level; a subdirectory is refused (exit 3). Exit 0, printing nothing, is a pass. Exit 1
   lists each path that holds a secret, by name or by value, once, with where it was found (in
   the working tree, staged, in a commit), and never the value. One found in the working tree
   or staged: take it out of the index and out of the project, and never push it. One found in
   a commit: removing the file is not enough, since the push would publish the commit too; the
   history has to be rewritten, or the project rendered afresh in a new directory, before
   anything is pushed.
   Exit 3 names why the check could not run, a git command that failed included. The
   repository is public from step 6 on, so run the last two commands again before every later
   `vecten github push` (steps 9, 10, 12 and 15), and push only after exit 0.
5. **Record the environment.** Before the first thing that leaves the laptop, add an entry to
   `environments` in `<created>`:

   ```json
   {"combination": "<combination>", "project": "<name>", "env": "prod",
    "repository": "<sandbox-org>/<name>", "created_at": "<now>", "destroyed_at": null}
   ```

   where `<now>` is `date -u +%Y-%m-%dT%H:%M:%S+00:00`. `live cost` reads `combination`,
   `project`, `env`, `created_at` and `destroyed_at`; `repository` is for you.
6. **Repository.** Create it, then make it public, since a free organisation gives environments
   to public repositories only:

   ```sh
   vecten github init
   ~/vecten-live-tools/scripts/live/live run -- \
     gh repo edit <sandbox-org>/<name> --visibility public --accept-visibility-change-consequences
   ```

   `github init` prints that it pushed, and
   `live run -- gh repo view <sandbox-org>/<name> --json visibility` says `PUBLIC` (not yet
   tried against a live account).
7. **Bootstrap.** `vecten bootstrap --env prod`. It prints the state bucket, the identities and
   the GitHub environment it prepared. On Scaleway it finds the project holding the zone
   itself, which rests on the zone setup of setup item 4 (not yet tried against a live
   account).
8. **Snowflake deploy user.** On Snowflake only. The environment gets a deploy user of its own,
   as `docs/deploy-aws.md` (step 4) and the Snowflake section of the project's
   `docs/runbook.md` describe: a key-pair service user whose default role holds CREATE
   DATABASE, CREATE WAREHOUSE, CREATE ROLE, CREATE USER and MANAGE GRANTS on the account, and
   nothing else, on a key-pair-only sign-in policy. Never deploy as the `livecheck`
   connection's user: it is ACCOUNTADMIN, and would hide the permission mistakes the check
   exists to find. `<NAME>` is `<name>` in upper case with its hyphens as underscores.
   1. A key pair, inside the project's `.vecten/`, which the project's `.gitignore` keeps out
      of git; the private key's `.key` name makes `check-public` refuse it if it is ever
      staged, committed, or no longer ignored:

      ```sh
      mkdir -p <project>/.vecten/deploy
      openssl genrsa 2048 | openssl pkcs8 -topk8 -nocrypt -out <project>/.vecten/deploy/deploy.key
      openssl rsa -in <project>/.vecten/deploy/deploy.key -pubout \
        -out <project>/.vecten/deploy/deploy.pub
      ```

   2. Write `<run>/<combination>-deploy-user.sql`, with the public key as one line without
      its `-----BEGIN` and `-----END` lines (`grep -v -- ----- deploy.pub | tr -d '\n'`), and
      run it as ACCOUNTADMIN through the wrapper (not yet tried against a live account):

      ```sql
      USE ROLE ACCOUNTADMIN;
      CREATE ROLE DEPLOY_<NAME>_PROD COMMENT = 'live check <name>';
      GRANT CREATE DATABASE, CREATE WAREHOUSE, CREATE ROLE, CREATE USER, MANAGE GRANTS
        ON ACCOUNT TO ROLE DEPLOY_<NAME>_PROD;
      CREATE USER DEPLOY_<NAME>_PROD TYPE = SERVICE DEFAULT_ROLE = DEPLOY_<NAME>_PROD
        RSA_PUBLIC_KEY = '<public key>' COMMENT = 'live check <name>';
      GRANT ROLE DEPLOY_<NAME>_PROD TO USER DEPLOY_<NAME>_PROD;
      CREATE DATABASE ADMIN_<NAME>_PROD COMMENT = 'live check <name>: deploy sign-in policy';
      CREATE AUTHENTICATION POLICY ADMIN_<NAME>_PROD.PUBLIC.DEPLOY_SIGN_IN
        AUTHENTICATION_METHODS = ('KEYPAIR');
      ALTER USER DEPLOY_<NAME>_PROD
        SET AUTHENTICATION POLICY ADMIN_<NAME>_PROD.PUBLIC.DEPLOY_SIGN_IN;
      ```

      ```sh
      ~/vecten-live-tools/scripts/live/live run -- \
        snow sql -c livecheck -f <run>/<combination>-deploy-user.sql
      ```

      Add `"snowflake": ["USER DEPLOY_<NAME>_PROD", "ROLE DEPLOY_<NAME>_PROD",
      "DATABASE ADMIN_<NAME>_PROD"]` to the environment's entry in `<created>`.
   3. Store the user and its key, as the project's runbook says, the key by a redirect from
      its file. Write `DEPLOY_<NAME>_PROD` alone to `<project>/.vecten/deploy/user`, then:

      ```sh
      vecten secret set DEPLOY_SNOWFLAKE_USER --env prod < <project>/.vecten/deploy/user
      vecten secret set DEPLOY_SNOWFLAKE_PRIVATE_KEY --env prod \
        < <project>/.vecten/deploy/deploy.key
      ```

      `vecten secret set` reads the value from standard input when that is not a terminal and
      drops one final newline. Each prints `stored <NAME> in the prod secrets store`. Claude
      Code's permission check refuses the private-key line even with the command sandbox
      off: send it to the maintainer as one `!` line for all the Snowflake projects, and
      record the hand-off.

   On every cloud, `vecten next` names any other secret the project declares.
9. **Push and deploy.** After the check of step 4, `vecten github push`, then
   `vecten deploy --env prod`. Deploy dispatches
   the apply workflow and follows it; it exits 0 when Terraform applied and every host shipped.
   Then `vecten github push` again, to push the `deployed_commit` deploy recorded. A failed
   run is a finding: its URL goes in the row. On Snowflake the first deploy ships no host until
   an ACCOUNTADMIN has created the MCP's identity (`docs/mcp-identity.md`, "A Snowflake
   warehouse the platform builds"). Print the script, run it, record the run and push:

   ```sh
   vecten mcp provisioner-script --env prod > <project>/.vecten/provisioner.sql
   ~/vecten-live-tools/scripts/live/live run -- \
     snow sql -c livecheck -f <project>/.vecten/provisioner.sql
   vecten mcp provisioner-script --env prod --confirm-run
   vecten github push
   ```

   In the full form the `>` goes at the end of the wrapper line, which takes it out of the
   launcher's own form, so that line runs with the command sandbox off (How commands run,
   item 1). The wrapper and `uv` print nothing on standard output, so the file holds only the
   SQL and its `-- then:` comments. The push ships every host.
10. **Sign-in setup.** Run `vecten next --json` and answer its items for `prod`, running it
    again after each:

    - "Which OIDC issuer and client id": the client id is what `show oidc-client-id` prints.

      ```sh
      vecten answer mcp.oidc_issuer https://accounts.google.com
      vecten answer mcp.oidc_client_id <client id>
      ```

    - "Who is the first admin": `vecten answer mcp.admins <address>`, where `<address>` is what
      `show admin-email` prints.
    - "Register … /oidc/callback": the address is registered already (setup item 12). Store the
      client secret from the credential home through the wrapper, then confirm:

      ```sh
      ~/vecten-live-tools/scripts/live/live run --cwd <project> \
        --stdin-file google/oidc-client-secret -- \
        uv run --no-project --python <cli>/bin/python \
        vecten secret set MCP_OIDC_CLIENT_SECRET --env prod
      vecten answer oidc_registered.prod yes
      ```

      The first command prints `stored MCP_OIDC_CLIENT_SECRET in the prod secrets store` (not
      yet tried against a live account).
    - "Push the project's changes": the check of step 4, then `vecten github push`, which
      waits for the ship.
    - "Should sync failures be posted to a webhook?": `vecten answer alert_webhook.prod no`.
    - "Sign in to the MCP as an admin": goes into [the sign-in sitting](#the-sign-in-sitting),
      step 13; so does every item that follows it, such as "Who should have access first".

    An item this list does not name is a gap in this page: record it, answer it from what its
    own text says if that is a fact you have, and otherwise put it in the sign-in sitting.
11. **One pipeline run.** The `placeholder` source never syncs, so trigger `dbt_build` by
    hand on the deployed host using the cloud instructions below.

    **Postgres laptop substitute.** Use the following commands only when the maintainer
    has narrowed a Postgres combination to the laptop. They replace the deployed trigger.
    Start the generated project with the CLI under test outside the live wrapper, which
    blocks the Docker socket. On the upgrade run, step 12 switches to the candidate.

    ```sh
    cd <project> && VECTEN_IMAGE_REGISTRY=ghcr.io/vecten <cli>/bin/vecten up --json
    ```

    New local DAGs start paused. In the generated project’s scheduler, list the DAGs until
    `dbt_build` appears. Then unpause it, trigger it and note the run ID.

    ```sh
    docker compose --env-file <project>/.env --profile '*' \
      -f <project>/.vecten/stack/docker-compose.yml exec -T airflow-scheduler \
      airflow dags list
    docker compose --env-file <project>/.env --profile '*' \
      -f <project>/.vecten/stack/docker-compose.yml exec -T airflow-scheduler \
      airflow dags unpause dbt_build
    docker compose --env-file <project>/.env --profile '*' \
      -f <project>/.vecten/stack/docker-compose.yml exec -T airflow-scheduler \
      airflow dags trigger dbt_build
    docker compose --env-file <project>/.env --profile '*' \
      -f <project>/.vecten/stack/docker-compose.yml exec -T airflow-scheduler \
      airflow dags list-runs dbt_build
    ```

    Repeat the last command until that run reaches `success`. If it fails, record the
    failure in the [results file](#the-results-file).

    If the maintainer narrows a Snowflake combination to the laptop, check Airflow and run
    `<cli>/bin/vecten dbt-build-local --json` from `<project>` to build on the emulator.
    The local Snowflake stack has no warehouse for the `dbt_build` DAG.

    **Deployed trigger.** On AWS, run this on the platform host through SSM
    ([A shell on a host](#a-shell-on-a-host)):

    ```sh
    sudo docker exec $(sudo docker ps --filter name=scheduler --format {{.Names}} | head -1) \
      airflow dags trigger dbt_build
    ```

    then the same with `airflow dags list-runs dbt_build` in place of the trigger, until the
    run is `success`. On Azure, run the same two commands, without `sudo`, through Run Command
    ([A shell on a host](#a-shell-on-a-host)). On Scaleway, which has no run command, open
    the shell overlay ([A shell on a host](#a-shell-on-a-host)) as soon as the first deploy
    has finished, and keep it until Destroy. Send the maintainer one `!` line that
    pipes this script into `bash -s` on the host; it triggers a run under its own ID and waits
    up to 20 minutes for it to finish:

    ```sh
    S=$(docker ps --filter name=scheduler --format '{{.Names}}' | head -1)
    R=live-$(date -u +%Y%m%dT%H%M%SZ)
    docker exec $S airflow dags trigger dbt_build -r $R > /dev/null 2>&1 || { echo "$R trigger failed"; exit 1; }
    for i in $(seq 60); do
      L=$(docker exec $S airflow dags list-runs dbt_build -o plain 2>/dev/null | grep -F " $R ")
      case "$L" in *" success "*|*" failed "*) break ;; esac
      sleep 20
    done
    echo "$R ${L:-no such run}"
    ```

    It prints the run ID and the run's row. Record both: the check passes only when the row's
    state is `success`. "Triggered" is not a result. `vecten issues --env prod` needs
    `vecten login`, so once the sitting's login has completed (step 13) it lists no failure of
    `dbt_build`.
12. **Upgrade path only.** After step 11 passes on `<previous>`, switch the project to the
    candidate CLI: from here on, `<cli>` is `<run>/cli/<candidate>`. Then:

    ```sh
    vecten update
    ~/vecten-live-tools/scripts/live/live project candidate <project> <candidate>
    ```

    On a project with an extension, `vecten update` leaves the locks pinning the previous
    version, and a deploy of them refuses (`requirements-airflow.lock is stale`), so lock it
    now, before anything is pushed. `lock` runs both images through the laptop's Docker with
    `--pull=never` and no `--platform`, so pull them for the laptop's own platform first, and
    run it outside the wrapper:

    ```sh
    docker pull ghcr.io/vecten/vecten-airflow:<candidate>
    docker pull ghcr.io/vecten/vecten-mcp:<candidate>
    cd <project> && VECTEN_IMAGE_REGISTRY=ghcr.io/vecten \
      UV_FIND_LINKS=<the four TestPyPI addresses of Candidate step 5, comma-separated> \
      <cli>/bin/vecten lock
    ```

    `vecten extension new` needs the same two variables and runs outside the wrapper too: in
    it, the wrapper's sandbox refuses the `.claude` folder the new extension carries. Then run
    the check of step 4 before pushing.

    For an existing environment with a bound login route (including a container app), the
    upgrade must grant the setup host access to `MCP_GATE_DB_PASSWORD` before its first new
    ship. On Scaleway run `vecten bootstrap --env prod` now to update the host key's policy.
    On either cloud, pause the automatic push-triggered ship while updating the default branch.
    Run from the project checkout:

    ```sh
    gh workflow disable ship.yml
    vecten github push --no-wait
    vecten deploy --env prod
    gh workflow enable ship.yml
    ```

    Deploy applies the new infrastructure permissions and ships that commit. Re-enable the
    push workflow after a successful deploy. Environments without a bound login route use the
    ordinary sequence:

    ```sh
    vecten github push
    vecten deploy --env prod
    ```

    `update` prints `updated <previous> → <candidate>` and the files it changed. If a later
    candidate replaces this one, run `live project release <project>` before the next
    `vecten update`: update refuses workflows carrying the TestPyPI
    patch. The plan of the deploy and the result of every check that follows are the
    upgrade's evidence.

    Then run step 11 again on the candidate, and record the new run ID and its state. On
    Scaleway, this deploy removes the overlay's port-22 rule, because Terraform owns the
    security group's rules: create the rule again first, as the overlay's step 3 does. The
    key and the reboot are not needed again.
13. **The sign-in sitting.** As the next section says. Once `vecten login --complete` reports
    `authenticated: true`, answer the `vecten next` items that follow it for `prod`, as in step
    10. "Who should have access first":
    `vecten user add --email <address> --name <first name> --env prod`, with the address
    `show admin-email` prints and the first name `show admin-firstname` prints.
14. **A query through the MCP.** In the sitting, the maintainer asks one question through their
    AI chat interface connected to the MCP, such as "Which datasets can you see?"; their
    answer is the evidence.
15. **A push that ships.** Change one line of `README.md` in the project, run the check of
    step 4, then `vecten github push -m "live: ship check"`. It exits 0 once the ship it
    started succeeds.
16. **The release's own checks** for this combination, each with its row. On Scaleway, a
    check that needs a shell on the host uses the overlay opened at step 11.
17. **The shell overlay** on Scaleway stays until Destroy, which deletes its key; the rule
    goes with the security group.
18. **Destroy**, as [Destroy](#destroy) says, once every check on this environment has its
    result and no open decision needs the environment. On `azure-postgres`, when the
    [Azure restore rehearsal](#azure-restore-rehearsal) is owed, run it first: Destroy's
    `--delete-data` takes no final dump.

### The sign-in sitting

1. Collect everything on one environment that needs a signed-in person: the `vecten login`
   device code, the query through the MCP, and every check
   of the release's own list that needs a browser (a gated app, a cookie read in the browser's
   developer tools).
2. Just before sending, run `vecten login --env prod --json`: it prints `verification_uri` and
   `user_code`.
3. Send the maintainer one message, steps numbered, each with what to send back:

   ```text
   Sign-in sitting for <combination> (<candidate>), about <minutes> minutes.
   1. Open <verification_uri>, enter <user_code>, sign in with Google. Send back: done.
   2. In your AI chat interface, connect the MCP at <the URL `vecten mcp connection --env prod`
      prints> and ask: "<question>". Send back: the answer's first lines.
   3. (Scaleway) Open https://airflow.<domain>, trigger dbt_build. Send back: done.
   4. <each browser check: what to open, what to look at, what to send back>
   ```

   The message goes in two parts. Send step 1 alone: a gated service refuses the admin until
   `vecten user add` has run, an administrative command needs the completed login, and the
   device code lapses after ten minutes. Once the maintainer sends back `done`, complete the
   login, run `vecten user add` and whatever else the remaining steps depend on (groups,
   grants, bindings), then send the remaining steps.
4. Carry on meanwhile with checks that need no person, on this environment or another.
5. When the answer comes: `vecten login --env prod --complete --json` prints
   `authenticated: true`. If the device code lapsed first, run step 2 again and send only the
   new code. Record each step's answer in its row.
6. On a shared Snowflake account, run `vecten group bind <group> <role> --env <env>`.
   Have the administrator run the grant, then repeat the bind command with `--confirm`.
   If a read times out, check `vecten group list --env <env>` for the recorded binding.

### A shell on a host

1. **AWS, through SSM.** Find the instances and run a command on one:

   ```sh
   ~/vecten-live-tools/scripts/live/live run -- aws ec2 describe-instances --region <region> \
     --filters Name=tag:vecten:project,Values=<name> Name=instance-state-name,Values=running \
     --query "Reservations[].Instances[].[InstanceId, Tags[?Key=='Name'] | [0].Value]" --output text
   ~/vecten-live-tools/scripts/live/live run -- aws ssm send-command --region <region> \
     --instance-ids <instance id> --document-name AWS-RunShellScript \
     --parameters 'commands=["<command>"]' --query Command.CommandId --output text
   ~/vecten-live-tools/scripts/live/live run -- aws ssm get-command-invocation --region <region> \
     --command-id <command id> --instance-id <instance id> \
     --query "[Status, StandardOutputContent, StandardErrorContent]" --output text
   ```

   Repeat the last command while the status is `Pending` or `InProgress`. The command text
   is the whole launcher line, so it may hold no `$(…)`: put the commands in a JSON file,
   `{"commands": [...]}`, and pass `--parameters file://<path>` instead.
2. **Azure, through Run Command.** Find the VM and run a script file on it as root:

   ```sh
   ~/vecten-live-tools/scripts/live/live run -- az vm list \
     --query "[?tags.\"vecten:project\"=='<name>'].[name,resourceGroup]" -o tsv
   ~/vecten-live-tools/scripts/live/live run -- az vm run-command invoke -g <group> \
     -n <vm> --command-id RunShellScript --scripts @<script file> \
     --query "value[0].message" -o tsv
   ```

   It waits for the script and prints its standard output and error.
3. **Scaleway, from the first deploy to Destroy.** A Scaleway host has no SSH access and no
   run-command service, so this overlay adds SSH. Open it once the first deploy has finished,
   because step 11's pipeline run needs it, before any upgrade, and keep it until Destroy:
   1. A key pair for this run:
      `mkdir -p <run>/ssh && ssh-keygen -t ed25519 -N "" -C <name> -f <run>/ssh/<combination>`.
   2. The resources project, its server, zone, public address and security group:

      ```sh
      ~/vecten-live-tools/scripts/live/live run -- scw account project list -o json
      ~/vecten-live-tools/scripts/live/live run -- \
        scw instance server list project-id=<resources project id> zone=all -o json
      ```

      The resources project is the one whose description is `vecten:resources:<name>:prod`;
      the server's JSON holds `id`, `zone`, `public_ip.address` and `security_group.id`.
   3. The key and the firewall rule, then a reboot, at which the server takes the project's
      keys:

      ```sh
      ~/vecten-live-tools/scripts/live/live run -- scw iam ssh-key create name=<name> \
        public-key=@<run>/ssh/<combination>.pub project-id=<resources project id> -o json
      ~/vecten-live-tools/scripts/live/live run -- scw instance security-group create-rule \
        security-group-id=<security group id> protocol=TCP direction=inbound action=accept \
        ip-range=<your public address>/32 dest-port-from=22 dest-port-to=22 zone=<zone>
      ~/vecten-live-tools/scripts/live/live run -- \
        scw instance server reboot <server id> zone=<zone>
      ~/vecten-live-tools/scripts/live/live run -- scw instance server wait <server id> zone=<zone>
      ```

      Write the key's `id` in the results file: the destroy removes it. Your public address is
      what `curl -s https://checkip.amazonaws.com` prints; the settings allow that domain, so
      it runs in the command sandbox without a prompt.
   4. The shell, outside the wrapper:

      ```sh
      ssh -F none -i <run>/ssh/<combination> -o IdentitiesOnly=yes \
        -o UserKnownHostsFile=<run>/ssh/known_hosts -o StrictHostKeyChecking=accept-new \
        root@<public address> '<command>'
      ```

      Claude Code's permission check refuses this `ssh` without a prompt. Send the maintainer
      one `!` line that pipes a check script into `bash -s` on each host, and record it in
      Hand-offs.
   5. Run the checks and record them. [Destroy](#destroy) deletes the key; the rule goes with
      the security group.

### Findings

1. A check that fails is a finding. Reproduce it once.
2. Write its row: FAIL, the command, the key output or run URL, and what you expected.
3. Propose "blocks" (the release waits for its fix) or "follow-up" (an issue for later), and
   tell the maintainer at once, in one message: the check, what happened, your proposal.
4. While the decision is open, do only work that stands either way:
   - checks the finding does not touch;
   - the fix, on its own branch from `origin/release/<version>`, with the failing test first,
     as a pull request against `release/<version>`:

     ```sh
     ~/vecten-live-tools/scripts/live/live run --github upstream -- \
       git switch --create fix/<short-name> origin/release/<version>
     # the failing test, then the fix; the unit tests and ruff of AGENTS.md pass, run as
     # .venv/bin/pytest … and .venv/bin/ruff … in place of uv run pytest and uv run ruff
     ~/vecten-live-tools/scripts/live/live run --github upstream -- git add <files>
     ~/vecten-live-tools/scripts/live/live run --github upstream -- \
       git commit -m "fix(<scope>): <what>"
     ~/vecten-live-tools/scripts/live/live run --github upstream -- git push origin fix/<short-name>
     ~/vecten-live-tools/scripts/live/live run --github upstream -- \
       gh pr create --repo vecten/vecten-open --base release/<version> --head fix/<short-name> \
       --title "fix(<scope>): <what>" --body "<the finding, the failing test, the fix>"
     ```

     The exception is a fix that adds or changes a file under `.github/workflows/`: the App
     holds no Workflows permission, so GitHub refuses its push. Commit it as above, skip the
     push and the pull request, write the commit to a patch, and send the maintainer its path
     with the pull request's title and body; they push the branch and open the pull request.
     Record the hand-off.

     ```sh
     ~/vecten-live-tools/scripts/live/live run --github upstream -- \
       git format-patch -1 --stdout > <run>/fix-<short-name>.patch
     ```

5. Not while it is open: checks downstream of the finding, a new candidate, destroying an
   environment the fix would be retested on, the ticks, the release commit.
6. When nothing of the first kind is left, run `live cost spent` (Rules, item 3), then stop and
   tell the maintainer that the run waits for their decision.
7. After a blocking fix: cut the next candidate with `--with origin/fix/<short-name>`, and move
   each environment still up to it as One combination step 12 does, with
   `live project release <project>` before `vecten update`. A fix that touches
   `.github/workflows/` reaches a candidate only once the maintainer has merged it into
   `release/<version>`: cut the next candidate without its `--with`, since the App's push of a
   candidate branch that merges it is refused too (not yet tried against a live account). A
   result recorded on the earlier candidate stands unless the fix changed a file its check
   exercises. To see which:

   ```sh
   ~/vecten-live-tools/scripts/live/live combos affected v<earlier candidate> v<candidate>
   ```

   It compares the trees beneath the two candidates' bump commits, so the version files every
   bump changes do not count. The first line names the file map it read; each line after it
   names a combination and the changed files that touch it; the last, `untouched:`, the
   combinations nothing touches. Rerun the checks of the
   combinations it names, and only those; when it names none (`untouched:` lists all seven),
   nothing reruns live.
8. A follow-up: the maintainer opens the issue, or you open it on their word with
   `live run --github upstream -- gh issue create --repo vecten/vecten-open`; its link goes in
   the row's note.

### Azure restore rehearsal

On Azure the final dumps `vecten destroy` takes are a deleted environment's only lasting copy
of its data. The rehearsal restores them on `azure-postgres` and records what came back. It is
not owed on every release. A release owes it when a change since the last rehearsal can alter
the dumps or their restore: which databases and roles are dumped, how they are taken, stored or
checked, or how they are restored. Otherwise the last recorded rehearsal stands, and the results
name the candidate that ran it. The maintainer can ask for one on any release.

The paths below are where such changes usually land, not a complete list. Read each change
they show, and judge any other change by the same rule:

```sh
~/vecten-live-tools/scripts/live/live run --github upstream -- \
  git diff --stat v<last rehearsal candidate>^ origin/release/<version> -- \
  packages/vecten/src/vecten/deploy/azure/ship.py \
  packages/vecten/src/vecten/deploy/azure/control.py \
  packages/vecten/src/vecten/deploy/control.py \
  packages/vecten/src/vecten/deploy/vm/apply.py \
  packages/vecten/src/vecten/scaffold/template/docs/runbook.md.jinja \
  terraform/azure packages/vecten-shared/src/vecten_shared/versions.toml
```

These are the final dumps (`final_dumps` in `azure/ship.py`), the destroy that calls them, the
VM agent that runs `pg_dump`, the runbook's Azure "Restore the databases", the servers, and the
Postgres major version. The last rehearsal's candidate is in the evidence line under the
rehearsal's task in the Azure live-checks list. It runs after every other check on that environment and before
[Destroy](#destroy). `<project>` is that environment's project; `az` lines run through the
wrapper; `psql`, `pg_dump` and `pg_restore` are Postgres 17's. Without a local Postgres 17,
run them from the `postgres:17` image with Docker running, outside the command sandbox. That
image has no system CA store, so mount a CA bundle such as certifi's `cacert.pem` and use
`sslrootcert=<mounted path>` in place of `sslrootcert=system`.

1. Set `database_public_cidrs` in `deploy/envs/prod.tfvars` to your address, then push and
   deploy as One combination step 9 does: the check of its step 4, `vecten github push`,
   `vecten deploy --env prod`, and `vecten github push` again for the `deployed_commit` it
   records; `vecten deploy` refuses while `deploy/` or `vecten.toml` holds a change GitHub does
   not have. Sign in to each server as `vecten_admin`, as the generated
   runbook's "Admin access" shows, and write to `<run>/azure-postgres-before.txt` what the
   restore must bring back:

   ```sql
   -- every server: the roles and their memberships
   SELECT m.rolname AS member, r.rolname AS role FROM pg_auth_members a
     JOIN pg_roles m ON m.oid = a.member JOIN pg_roles r ON r.oid = a.roleid
    WHERE m.rolname !~ '^(pg_|azure)' ORDER BY 1, 2;
   -- each database: who owns what
   SELECT n.nspname, c.relname, pg_get_userbyid(c.relowner) FROM pg_class c
     JOIN pg_namespace n ON n.oid = c.relnamespace
    WHERE n.nspname !~ '^(pg_|information_schema)' AND c.relkind IN ('r', 'v', 'm')
    ORDER BY 1, 2;
   ```

   The person of the sign-in sitting has a role there, made by the MCP, and the query of step
   14 answered.
2. Destroy with the final dumps, that is without `--delete-data`:
   `vecten destroy --env prod --confirm prod --json`. Write the dump paths it prints into
   `<results>`.
3. Destroy cleared `deployed_commit` in `vecten.toml`, so push and deploy again as in step 1:
   the check, `vecten github push`, `vecten deploy --env prod` with the same tfvars, and
   `vecten github push`.
4. Follow the generated `docs/runbook.md`, "Restore the databases", the path after a destroy,
   line by line, every placeholder filled from the step before. A line that fails, or works
   only after a change, is a finding against the runbook ([Findings](#findings)).
5. `vecten ship --env prod`. It exits 0 only once every host answers, which needs the service
   logins (`loader`, `airflow`, `mcp_state`, `provisioner`, `impersonator`) to sign in with
   the passwords the deploy of step 3 gave them.
6. Write the same queries' results to `<run>/azure-postgres-after.txt` and `diff` the two
   files: every owner and membership matches. In a sign-in sitting, the maintainer asks the
   question of step 14 again; the same answer is the evidence that the MCP's registry and the
   people's roles agree.
7. Record one row per step, `azure-postgres: restore rehearsal <n>`, then go on to Destroy,
   whose `--delete-data` removes the restored environment.

### Destroy

For each environment of `<created>` whose `destroyed_at` is `null`, once its checks are done.
`vecten` commands are the project form. Every `aws`, `scw` and `az` line in steps 4 to 6 runs
through the wrapper: put `~/vecten-live-tools/scripts/live/live run --` in front of it.

1. On Snowflake, note `snowflake_base` under `[environments.prod]` in `<project>/vecten.toml`
   first: destroy clears it. Call it `<BASE>`.
2. Destroy the infrastructure and the data:

   ```sh
   vecten destroy --env prod --confirm prod --delete-data prod --json
   ```

   It prints `state_bucket` among its fields; note it. On Snowflake it may refuse with nothing
   destroyed and print the statements an ACCOUNTADMIN runs. Run them, then destroy again:

   ```sh
   ~/vecten-live-tools/scripts/live/live run -- \
     snow sql -c livecheck -q "USE ROLE ACCOUNTADMIN; <the statements, in order>"
   ```

3. On Snowflake, drop the deploy user of One combination step 8, now that destroy no longer
   needs it, then delete its key pair (`rm -r <project>/.vecten/deploy`):

   ```sh
   ~/vecten-live-tools/scripts/live/live run -- snow sql -c livecheck -q \
     "USE ROLE ACCOUNTADMIN;
      ALTER USER IF EXISTS DEPLOY_<NAME>_PROD UNSET AUTHENTICATION POLICY;
      DROP USER IF EXISTS DEPLOY_<NAME>_PROD; DROP DATABASE IF EXISTS ADMIN_<NAME>_PROD;
      DROP ROLE IF EXISTS DEPLOY_<NAME>_PROD;"
   ```

   Then confirm nothing of the environment stays outside Terraform:

   ```sh
   ~/vecten-live-tools/scripts/live/live run -- snow sql -c livecheck -q \
     "USE ROLE ACCOUNTADMIN; SHOW DATABASES LIKE '%<BASE>%'; SHOW ROLES LIKE '%<BASE>%';
      SHOW USERS LIKE '%<BASE>%'; SHOW WAREHOUSES LIKE '%<BASE>%';
      SHOW SECURITY INTEGRATIONS LIKE '%<BASE>%'; SHOW USERS LIKE '%<NAME>%';
      SHOW ROLES LIKE '%<NAME>%'; SHOW DATABASES LIKE '%<NAME>%';"
   ```

   Every listing is empty. A row whose name ends in `<BASE>_PROD` or `<NAME>_PROD` is this
   run's: drop it with `DROP <kind> IF EXISTS <name>;` and list again. Any other row is not the
   run's (not yet tried against a live account).
4. On AWS, remove what bootstrap made, with `<account>` from
   `aws sts get-caller-identity --query Account --output text`:

   ```sh
   # The environment's secrets
   aws secretsmanager list-secrets --region <region> \
     --filters Key=name,Values=vecten/<name>/prod/ --query "SecretList[].Name" --output text
   aws secretsmanager delete-secret --region <region> --secret-id <secret> \
     --force-delete-without-recovery
   # The state bucket, versioned, so every version goes first
   aws s3api list-object-versions --bucket <state bucket> --output json \
     --query "{Objects: [Versions, DeleteMarkers][].{Key: Key, VersionId: VersionId}}" \
     > <run>/<combination>-versions.json
   aws s3api delete-objects --bucket <state bucket> \
     --delete file://<run>/<combination>-versions.json
   aws s3api delete-bucket --bucket <state bucket>
   # The deploy and plan roles: for <role> in <prefix>-deploy and <prefix>-plan
   aws iam list-attached-role-policies --role-name <role> \
     --query "AttachedPolicies[].PolicyArn" --output text
   aws iam detach-role-policy --role-name <role> --policy-arn <policy arn>
   aws iam list-role-policies --role-name <role> --query "PolicyNames" --output text
   aws iam delete-role-policy --role-name <role> --policy-name <policy name>
   aws iam delete-role --role-name <role>
   # The permissions boundary
   aws iam list-policy-versions --policy-arn arn:aws:iam::<account>:policy/<prefix>-boundary \
     --query "Versions[?!IsDefaultVersion].VersionId" --output text
   aws iam delete-policy-version --policy-arn arn:aws:iam::<account>:policy/<prefix>-boundary \
     --version-id <version>
   aws iam delete-policy --policy-arn arn:aws:iam::<account>:policy/<prefix>-boundary
   ```

   Run `delete-secret`, `detach-role-policy`, `delete-role-policy` and `delete-policy-version`
   once per name the listing before them prints; skip `delete-objects` when `Objects` is
   empty, and repeat the list and delete when the listing held more than 1000 versions. Leave
   the account's GitHub OIDC provider: every AWS environment of the account shares it
   (not yet tried against a live account).
5. On Scaleway, remove what bootstrap made. `<resources id>` and `<state id>` are the projects
   whose descriptions are `vecten:resources:<name>:prod` and `vecten:state:<name>:prod`
   (`scw account project list -o json`):

   ```sh
   # Secrets in the resources project
   scw secret secret list project-id=<resources id> region=all -o json
   scw secret secret delete <secret id> region=<region>
   # The overlay's SSH key, if the run added one
   scw iam ssh-key delete <ssh key id>
   # Each application named <prefix>-deploy, -plan, -platform, -mcp or -main
   scw iam application list -o json
   scw iam api-key list bearer-id=<application id> -o json
   scw iam api-key delete <access key>
   scw iam policy list application-ids.0=<application id> -o json
   scw iam policy delete <policy id>
   scw iam application delete <application id>
   # The state bucket, vecten-<name>-prod-state-<first 8 characters of the state id>
   scw object bucket delete <state bucket> region=<region>
   # The two projects
   scw account project delete project-id=<resources id>
   scw account project delete project-id=<state id>
   ```

   If a project refuses deletion because it still holds something, the error names it: list
   that kind with `scw <product> … list project-id=<id> -o json`, delete what the list shows,
   and write the commands into this page in the run's pull request
   (not yet tried against a live account).
   The state bucket is versioned, and `scw object bucket delete` refuses it while old versions
   remain (`BucketNotEmpty`, every time). Deleting versions needs the S3 API with a Scaleway
   key, which the wrapper does not hand to `aws`, so the bucket and its two projects are a
   hand-off: the maintainer empties the bucket in the Scaleway console (Object Storage, the
   bucket, Empty bucket), then the agent reruns the delete and the two project deletions.
6. On Azure, remove what bootstrap made. `<vault prefix>`, `<dns zone group>`, the subscription,
   `<resource group>` and `<state group>` are `vault_prefix`, `dns_zone_group`, `subscription`,
   `resource_group` and `state_group` in `cloud_ids` under `[environments.prod]` in
   `<project>/vecten.toml`. First prove both groups are this run's, since a group is deleted
   with everything in it:

   ```sh
   az group show -n <resource group> --query tags -o json
   az group show -n <state group> --query tags -o json
   az resource list -g <resource group> --query "[].[type, name]" -o tsv
   az resource list -g <state group> --query "[].[type, name]" -o tsv
   ```

   Each group's tags are `vecten:project` = `<name>`, `vecten:env` = `prod` and `vecten:role` =
   `environment` or `state`, and its name is the one `cloud_ids` records for an entry of
   `<created>`, `<prefix>-<six hex characters>` or that with `-state`; bootstrap refuses to write to a group whose tags name another environment, so
   tags it wrote are this run's. After `vecten destroy`, `<resource group>` holds exactly the
   five vaults `<vault prefix>-platform`, `-mcp`, `-setup`, `-admin` and `-deploy`, and
   `<state group>` exactly the storage accounts `state_account` and `backups_account` of
   `cloud_ids` and the identities `<prefix>-deploy` and `<prefix>-plan`. Anything else, or tags
   that differ, means the group is not only this run's: delete nothing on Azure, and report the
   listing to the maintainer. Otherwise remove the deploy identity's role on the DNS zone, which
   sits outside both groups, while the identity still exists, then the groups:

   ```sh
   # The deploy identity's role on the DNS zone
   az identity show -g <state group> -n <prefix>-deploy --query principalId -o tsv
   az role assignment list \
     --scope /subscriptions/<subscription>/resourceGroups/<dns zone group>/providers/Microsoft.Network/dnszones/<azure-zone> \
     --query "[?principalId=='<principal id>'].id" -o tsv
   az role assignment delete --ids <assignment id>
   # The two resource groups, with the vaults, the state and backups accounts, the identities
   # and every role assigned inside them
   az group delete -n <resource group> --yes
   az group delete -n <state group> --yes
   # The five vaults verified above, which Azure keeps deleted for seven days under names a
   # later bootstrap reuses: each one only if it was deleted from <resource group>
   az keyvault show-deleted -n <vault> --query properties.vaultId -o tsv
   az keyvault purge -n <vault>
   ```

   Run both once per vault of the five, `<vault prefix>-platform`, `-mcp`, `-setup`, `-admin`
   and `-deploy`, and purge one only when `show-deleted` prints
   `/subscriptions/<subscription>/resourceGroups/<resource group>/providers/Microsoft.KeyVault/vaults/<vault>`.
   Leave any other deleted vault, even one whose name starts with `<vault prefix>-`, and report
   it to the maintainer. Leave the subscription's `Vecten Blob Data
   Writer` role: every Azure environment of the subscription shares it (not yet tried against a
   live account).
7. Delete the repository:
   `~/vecten-live-tools/scripts/live/live run -- gh repo delete <sandbox-org>/<name> --yes`.
8. Set the entry's `destroyed_at` in `<created>` to `<now>`. Leave `<project>` on the laptop:
   it holds the evidence.
9. Sweep:

   ```sh
   ~/vecten-live-tools/scripts/live/live cost sweep \
     --created .claude/live-checks-<version>.created.json
   ```

   Exit 0 proves the removal. Cloud APIs can list a just-destroyed resource for a while: on
   AWS the tagging API kept terminated instances, their volumes and rules for more than
   twenty minutes after the destroys. So on an exit 1 right after a destroy, check each line
   with its own service (`aws ec2 describe-instances` shows `terminated`, `describe-volumes`
   and `describe-security-group-rules` with the project tag list nothing) before you treat it
   as a leftover. The sweep does not list Scaleway buckets or projects either: step 5's
   listings are that check. Exit 1: a `leftover:` line whose project and environment are an
   entry of `<created>` is the run's; remove it with the matching command above, then sweep
   again. A line of any other project is not the run's: never remove it. An exit 1 whose every
   line also appeared in the Start sweep's output counts as clean for this run, and those lines
   go in the report; a line that did not appear there is new, and you report it to the
   maintainer at once. Exit 4: the sweep could not look, which is not a pass; run it
   again, and report the `could not list` lines if it persists. The sweep does not look at
   Snowflake: step 3 is that check.

   Step 6 purges the environment's deleted Key Vaults. A vault it missed, or one whose purge
   had not finished, shows as a `leftover: azure deleted-vault` line of the run's own entry.
   Once such lines are the only ones of the run's entries left, purge them, so a later run can
   reuse their names:

   ```sh
   ~/vecten-live-tools/scripts/live/live cost sweep --purge-deleted-vaults \
     --created .claude/live-checks-<version>.created.json
   ```

   It purges only the deleted vaults of Azure environments `<created>` marks destroyed, never
   another project's, and prints `purge requested: <vault>` for each. A purge takes minutes:
   sweep again later, and the lines are gone.

   The Google Cloud destroy steps come with Google Cloud deployment. The sweep already lists
   Google Cloud: labelled resources, `vecten-` service accounts, the project's own labels and
   Cloud SQL backups that outlived their instance, each under the environment its project's
   labels name. `--delete-retained-backups` deletes the backups of Google Cloud environments
   `<created>` marks destroyed, never another project's, and prints
   `delete requested: <backup>` for each.

### Finish

1. Record the ledger and tick the specs on one branch:

   ```sh
   ~/vecten-live-tools/scripts/live/live run --github upstream -- \
     git switch --create docs/live-checks-<version> origin/release/<version>
   ~/vecten-live-tools/scripts/live/live combos record <combination> v<candidate>
   ```

   `record` runs once for each combination whose standing regression passed in full, with the
   candidate it last passed on. It writes the checkout's own `scripts/live/ledger.toml`, and
   refuses where there is none; it prints `ledger <that file>`, then
   `<combination> = v<candidate>`.
2. For each passed check, tick its task in the `tasks.md` or `live-checks.md` found during planning.
   Add one evidence line under it in the form the file already uses:
   `  - Live, <candidate> on <cloud>: <what was seen>.` A check that passed on some of the clouds
   but not all stays unticked, with `  - Partly run live for <version> (<candidate>, <cloud>): …`. No
   account, account ID or hostname goes in.
3. Commit, push and open the pull request:

   ```sh
   ~/vecten-live-tools/scripts/live/live run --github upstream -- \
     git add scripts/live/ledger.toml .ai/openspec/changes
   ~/vecten-live-tools/scripts/live/live run --github upstream -- \
     git commit -m "docs(specs): live checks for <version>"
   ~/vecten-live-tools/scripts/live/live run --github upstream -- \
     git push origin docs/live-checks-<version>
   ~/vecten-live-tools/scripts/live/live run --github upstream -- \
     gh pr create --repo vecten/vecten-open --base release/<version> \
     --head docs/live-checks-<version> --title "docs(specs): live checks for <version>" \
     --body "<one line per check: task, result, candidate>"
   ```

4. Price what the run spent:

   ```sh
   ~/vecten-live-tools/scripts/live/live cost spent \
     --created .claude/live-checks-<version>.created.json
   ```

   Exit 3 means the run went over the $60 ceiling: say so in the report.
5. Send the maintainer the report: the results (counts of PASS, FAIL and BLOCKED, then each
   FAIL and BLOCKED row), the decisions still open, the `spent` total, anything still running
   (every entry of `<created>` without `destroyed_at`, and why), every hand-off of the run with
   its cause, and the pull requests opened.

### The Snowflake check

`snowflake-live.yml` runs the MCP's tests against the shared Snowflake account: provisioning,
acting as the signed-in person, app SQL and cleanup. No other check covers them on a real
account, and nothing starts the workflow but this check. It runs on the release branch's head
once the maintainer has merged the fixes and the ticks.

1. Fetch, and note the commit the release will be made from, `<sha>`:

   ```sh
   ~/vecten-live-tools/scripts/live/live run --github upstream -- git fetch origin
   ~/vecten-live-tools/scripts/live/live run --github upstream -- \
     git rev-parse origin/release/<version>
   ```

2. Start the workflow on the release branch:

   ```sh
   ~/vecten-live-tools/scripts/live/live run --github upstream -- \
     gh workflow run snowflake-live.yml --repo vecten/vecten-open --ref release/<version>
   ```

   It prints the new run's URL, whose last segment is `<run id>`, when GitHub returns one.
   When it prints none, find the run by branch, commit and event, repeating every few seconds
   until it appears. An unfiltered `gh run list` returns the latest run of any ref, so it can
   name an older run of another commit:

   ```sh
   ~/vecten-live-tools/scripts/live/live run --github upstream -- \
     gh run list --repo vecten/vecten-open --workflow snowflake-live.yml \
     --branch release/<version> --commit <sha> --event workflow_dispatch --limit 1 \
     --json databaseId,headSha,createdAt
   ```

3. Watch that run, then confirm it ran the commit of step 1 and passed:

   ```sh
   ~/vecten-live-tools/scripts/live/live run --github upstream -- \
     gh run watch <run id> --repo vecten/vecten-open --exit-status
   ~/vecten-live-tools/scripts/live/live run --github upstream -- \
     gh run view <run id> --repo vecten/vecten-open --json headSha,conclusion,url
   ```

   It counts only when `headSha` is the commit of step 1 and `conclusion` is `success`.
   Record one row, `snowflake-live: release head`, with the commit and the run's URL.

A failure is a finding ([Findings](#findings)). When anything merges into the release branch
after step 1, its head is no longer the commit that passed: run the steps again on the new
head before the release commit.

### The release commit

Only once no decision is open, the maintainer has merged the fixes and the ticks, every
finished OpenSpec change is archived (`packages/vecten/tests/test_openspec.py` passes), and
[the Snowflake check](#the-snowflake-check) has passed on the release branch's head:

1. Branch from the release branch:

   ```sh
   ~/vecten-live-tools/scripts/live/live run --github upstream -- git fetch origin
   ~/vecten-live-tools/scripts/live/live run --github upstream -- \
     git switch --create chore/release-<version> origin/release/<version>
   ```

2. Run `make changelog VERSION=<version> DRY_RUN=1`, read the section it prints, then run it
   without `DRY_RUN`. It moves the fragments in `changes/` and any entries under
   `## [Unreleased]` into a new `## [<version>] - <YYYY-MM-DD>` below it, removes the
   fragments and updates the compare links at the changelog's foot.
   Fragments land in each section sorted by file name, not by importance or merge order: reorder
   the entries within each section, using the dry run's output, before committing.
3. Before bumping the version, check that the platform and MCP deployment bundles match
   their expected SHA-256 hashes. From the repository root, keep the archives under
   `.claude/bundle-check-<version>/` so they can be compared after the bump. Confirm the
   test passes.

   ```sh
   mkdir -p .claude/bundle-check-<version>
   .venv/bin/pytest -vv --basetemp=.claude/bundle-check-<version>/before \
     packages/vecten/tests/test_git_ship.py -k ships_the_bytes_it_shipped_before_them
   ```

   Bump the version and confirm the lock:

   ```sh
   ~/vecten-live-tools/scripts/live/live run --github upstream -- \
     uv run vecten dev bump-version <version>
   ~/vecten-live-tools/scripts/live/live run --github upstream -- uv sync --locked --all-packages
   ```

   From the repository root, run the same check against the bumped version.

   ```sh
   .venv/bin/pytest -vv --basetemp=.claude/bundle-check-<version>/after \
     packages/vecten/tests/test_git_ship.py -k ships_the_bytes_it_shipped_before_them
   ```

   If the hashes changed, the `before` and `after` directories each hold the test's
   archives under `*/out/`. For each changed bundle (`platform` or `mcp`), extract its
   before and after archives into separate directories and run `diff -ru` on their contents.
   Use the working-tree diff from `bump-version` to account for each archive change, such as
   an image tag moving to the release version. Investigate any unexplained difference before
   updating a hash. For each accounted-for change, copy the new hash from `found` in the
   assertion output into that bundle’s `UNCHANGED_BUNDLES` entry. Rerun the test and include
   the updated hashes in the release commit.

4. Stage the changed tracked files, commit, push and open the pull request:

   ```sh
   ~/vecten-live-tools/scripts/live/live run --github upstream -- git add --update
   ~/vecten-live-tools/scripts/live/live run --github upstream -- \
     git commit -m "chore(release): <version>"
   ~/vecten-live-tools/scripts/live/live run --github upstream -- \
     git push origin chore/release-<version>
   ~/vecten-live-tools/scripts/live/live run --github upstream -- \
     gh pr create --repo vecten/vecten-open --base release/<version> \
     --head chore/release-<version> --title "chore(release): <version>" \
     --body "<the changelog's entries for <version>>"
   ```
5. After the maintainer merges it, open the pull request from `release/<version>` to `main`:

   ```sh
   ~/vecten-live-tools/scripts/live/live run --github upstream -- \
     gh pr create --repo vecten/vecten-open --base main --head release/<version> \
     --title "Release <version>" --body "<the changelog's entries for <version>>"
   ```

6. The rest is the maintainer's: they create `release/<next patch>` and move the open pull
   requests onto it before the merge, merge, push the tag `v<version>` and approve the
   `publish` run in the `release` environment (CONTRIBUTING.md, Releasing). A release takes
   one approval, for the packages; the images build after it and can take long, up to three
   hours; the release is done when the run's `release-page` job, the last after `verify`, is
   green.
7. Once the release is published, delete the run's candidate branches on
   `vecten/vecten-open`, one for each candidate the Run block lists; the candidate tags stay:

   ```sh
   ~/vecten-live-tools/scripts/live/live run --github upstream -- \
     git push origin --delete rc/<candidate>
   ```

   `rc/` branches are made by the release tooling, never merged, and deleted after the release
   (CONTRIBUTING.md, Branches).

## The results file

`<results>` is the run's local record; `.claude/` is ignored by git, so it never leaves the
laptop. It holds, in this order:

1. **Run**: the version, the candidates cut (tag, commit, publish run URL), `<previous>`, and
   the plan and estimate from Start.
2. **Results**: one table, one row per check, in the order the checks ran:

   ```text
   | Check | Result | Command | Evidence | Note |
   |---|---|---|---|---|
   | aws-postgres: deploy | PASS | `vecten deploy --env prod` | apply run <URL>, exit 0 | rc1 |
   ```

   `Check` names the combination and the step, or the change and task number
   (`extension-services 4.8`), or the pull request (`#123`). `Result` is PASS, FAIL or
   BLOCKED; a row without one is a check still to run. `Evidence` holds the key lines of the
   output or the run's URL; a BLOCKED row says what it waits for in `Note`. A rerun on a later
   candidate is a new row, never an edit of the old one.
3. **Decisions**: each finding, the proposal, the maintainer's answer when it comes.
4. **Hand-offs**: every time the run needed the maintainer for something other than the
   sign-in sitting or a finding's decision, with its cause.

`<created>` is the second file: `{"environments": [...]}`, one entry per environment as
[One combination](#one-combination-start-to-finish) step 5 shows, written when the
environment is recorded and given `destroyed_at` when Destroy step 8 is reached.

### Resuming

A new session starts here when `<results>` exists:

1. Read `<results>` and `<created>` in full.
2. Run Start steps 2 and 3, then the sweep of Start step 6: exit 0 means the created file
   accounts for everything that runs. Then price what the run has spent so far with
   `live cost spent` (Rules, item 3): exit 3 means ask the maintainer before continuing.
3. The newest candidate in the Run block is the one under test; install it again (Candidate
   step 5) if `<run>/cli/<candidate>` is missing.
4. For each entry of `<created>` without `destroyed_at`, run `vecten deploy --check --env prod`
   in its project: it says whether the environment is deployed. `<cli>` is the CLI the project
   is on: `<run>/cli/<candidate>` once its `vecten update` (One combination, step 12) has a
   PASS row, and `<run>/cli/<previous>` for an upgrade-path project whose update has none yet.
   `[project] scaffold_version` in its `vecten.toml` names that version.
5. Continue with the first row that has no result, in the order this page gives; never repeat
   a step that created something an entry of `<created>` already records.

## Proving run

The first run of this runbook, one combination from Start to its sweep, is itself a check of
the runbook. Every hand-off to the maintainer other than the sign-in sitting goes in the
results file's Hand-offs with its cause, and is fixed in the tooling or on this page before the
next release's run.
