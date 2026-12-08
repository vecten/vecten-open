# Deploying to Scaleway

For the person who runs `vecten deploy`: what an environment on Scaleway is made of, the steps in order, what it costs, and where to go once it runs.

## What you get

A Scaleway environment runs the project in two projects of your Scaleway organization. The
resources project holds an Instance per component (one for both under the `minimal` profile),
Managed Database for PostgreSQL instances on a private network, Secret Manager, an Object
Storage bucket, and `airflow.<domain>` and `mcp.<domain>` in Domains and DNS with Let's Encrypt
certificates; the state project holds only the Terraform state bucket. GitHub Actions runs
Terraform and ships the project as on AWS. Scaleway IAM offers no OIDC federation, so the jobs
sign in with scoped API keys that `vecten bootstrap` stores in GitHub: the deploy key as
`VECTEN_SCW_ACCESS_KEY` and `VECTEN_SCW_SECRET_KEY`, secrets of the GitHub environment that only
jobs declaring it receive, and a plan key, which reads the Terraform state and writes only its
lock objects, as repository secrets. Scaleway offers no instance identity and no run-command
API either: each VM holds an API key of its own, scoped to its secrets and its part of the
bucket, and pulls its bundles from the bucket.

## Before you start

You need a Scaleway organization and an administrator's API key, such as the Organization
Owner's, a Domains and DNS zone for the domain, the Scaleway CLI `scw` logged in with
`scw init`, and the GitHub CLI `gh`, logged in. `vecten next` offers each step when it is due;
in order:

## Steps

1. `vecten init --deploy` renders the deploy layer from the deploy answers:
   `deploy/envs/prod.tfvars`, the Terraform root `deploy/terraform/scaleway`, which references
   the module in this repository's `terraform/scaleway` at the release's tag, and the workflows.
2. `vecten github init` creates the GitHub repository and pushes.
3. `vecten bootstrap --env prod`, with your own Scaleway login, creates the two projects, the
   state bucket, the IAM applications with their policies and keys, and the GitHub environment
   `prod` with its variables and the deploy key. It finds the project holding the DNS zone
   itself and refuses when no project of the organization holds it. Keys expire after 365
   days; running bootstrap again within 30 days of an expiry rotates them.
4. `vecten secret set <NAME> --env prod --from-local` copies each secret the connectors read
   from `.env` to Secret Manager.
5. `vecten github push` commits and pushes, because CI deploys what GitHub holds.
6. `vecten deploy --env prod` dispatches the apply workflow from the laptop and follows it; the
   workflow runs Terraform, hands each VM its key and ships every host.

`vecten user add-admin <firstname> --env prod` reaches the warehouse over the database
instance's public endpoint, which exists only while `database_public_cidrs` in the tfvars lists
the addresses you connect from. `vecten destroy --env prod` takes a final snapshot of each
database first, the only guard against deletion Managed Databases offer. The rendered project's
`docs/runbook.md` covers what bootstrap creates, the VM's key and its rotation, shipping by
pull, admin access, restore and destroy.

## Recover from duplicate database instances

A failed apply can leave several Managed Database instances with the same name. When Vecten
reports their IDs, pause deploy and destroy runs for that environment until you know which ID
Terraform manages.

1. Open Managed Databases in the Scaleway console. Select the region from
   `deploy/envs/<env>.tfvars` and the project identified by `cloud_ids["project"]` under
   `[environments.<env>]` in `vecten.toml`. Find the instance IDs in the error.
2. Read the environment's Terraform state to identify the instance to keep. From
   `deploy/terraform/scaleway`, use your own Scaleway API key if the state bucket's policy grants your
   identity read access. Otherwise ask the person who ran bootstrap to perform this lookup.
   For the S3 backend, set `AWS_ACCESS_KEY_ID` to that operator's Scaleway access key followed by
   `@` and `cloud_ids["state_project"]`, and `AWS_SECRET_ACCESS_KEY` to its secret key.
   Substitute the environment name for `<env>` and its `state_bucket` value from
   `vecten.toml` for `<bucket>`. This example checks the database named with the
   `-state` suffix. For a name ending in `-warehouse`, use `"warehouse"` in the address.

       terraform init -reconfigure -backend-config=bucket=<bucket> -backend-config=key=<env>/scaleway.tfstate
       terraform state show 'module.environment.module.postgres["state"].scaleway_rdb_instance.this'

3. Keep the instance whose console ID matches the UUID in the resource's `id`.
   If the resource is missing or its ID matches none of the candidates, keep all candidates
   and contact Scaleway support with their IDs. For each extra instance, ask the application owners to compare its endpoint
   with their configured database hosts. Keep it if any owner or use is unknown. Once the
   owners confirm it is unused, preserve any data you need and delete that ID in the console. If an extra is stuck in `provisioning` and refuses deletion,
   give its ID to Scaleway support. Once only the tracked instance has that name, rerun
   `vecten deploy --env <env>`.

## Cost

`vecten estimate --cloud scaleway --json` prints the approximate monthly hosting cost for a
size and profile, from list prices gathered on the date it names. On 2026-10-16, both components
on Postgres:

| Size | Standard profile | Minimal profile |
|---|---|---|
| small | $107 | $84 |
| medium | $236 | $153 |

The `minimal` profile puts both components on one VM. Your own bill depends on region, traffic
and what the connectors load; the command is the estimate the project ships with, not a quote.

## Operating it

When you run `vecten ship --env <env>`, the CLI retrieves each managed PostgreSQL
instance’s certificate authority (CA) from the Scaleway API. The server certificate names the
instance’s private address. Endpoints such as the public admin endpoint use a different
address, so clients check the certificate chain against the instance’s CA and skip the
hostname check. After renewing an instance CA, ship the environment again to distribute it.

[Operating a running platform](operations.md) covers shipping, issues, rollback and key rotation;
the [admin panel](admin-panel.md) covers usage analytics; the rendered project's `docs/runbook.md`
covers restore and destroy for this cloud.

Back to the [docs index](README.md).
