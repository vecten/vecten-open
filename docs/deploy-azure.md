# Deploying to Azure

For the person who runs `vecten deploy`: what an environment on Azure is made of, the steps in order, what it costs, and where to go once it runs.

## What you get

An Azure environment runs the project in one subscription, in two resource groups. The
environment group holds a virtual machine per component (one for both under the `minimal`
profile), each with a managed identity of its own; Azure Database for PostgreSQL flexible
servers reached through private endpoints; a Key Vault per secret scope (a secret's name picks its
scope: `MCP_*` goes to `mcp`, `SETUP_*` to `setup`, `ADMIN_*` to `admin`, `DEPLOY_*` to `deploy`
and any other name to `platform`, so each VM reads only the vaults it needs); a storage account for
the bundles each ship delivers, dbt's artifacts and Airflow's logs; and `airflow.<domain>` and `mcp.<domain>` in Azure DNS with Let's
Encrypt certificates. The state group holds the Terraform state account, a backups account for
the final dumps `vecten destroy` takes, and the two identities GitHub Actions signs in as.

GitHub Actions runs Terraform and ships the project, putting each commit's code and settings on
the VMs and restarting the stack there, signing in through federated credentials: each job asks GitHub for an OIDC token, and `vecten` and Terraform exchange a fresh
one for every Azure token they need, so no Azure credential is stored in GitHub and a run
longer than an hour keeps its access. `vecten ship` reaches each VM through managed Run Command,
and each VM signs its own calls to Key Vault and Blob Storage as its managed identity.

## Before you start

The identity GitHub Actions deploys with is Contributor on the environment's resource group and
may grant the hosts' data roles there (Key Vault Secrets User and Officer, Storage Blob Data
Reader and the blob writer role below) to any service principal of the directory, itself
included. Outside that group it holds two roles: DNS Zone Contributor on the DNS zone, and the
blob writer role on the state account's `tfstate` container, so it can read, overwrite and
delete the environment's Terraform state, of which blob versioning keeps every earlier version.
Treat the GitHub environment that gates it as access to all of that.

You need Owner on the subscription, an Azure DNS zone for the domain in the same subscription,
the Azure CLI `az` signed in with `az login` and set to that subscription, and the GitHub CLI
`gh`, logged in. A new pay-as-you-go subscription runs at most 10 vCPUs per region, enough for
one environment of any size. `vecten next` offers each step when it is due; in order:

## Steps

1. `vecten init --deploy` renders the deploy layer from the deploy answers (the cloud, the
   domain, the DNS zone and the GitHub repository; the region defaults to `germanywestcentral`)
   and the size and profile in `vecten.toml`:
   `deploy/envs/prod.tfvars`, the Terraform root `deploy/terraform/azure`, which references the
   module in the Vecten Open repository's `terraform/azure` at the installed release's tag, and the workflows.
2. `vecten github init` creates the GitHub repository and pushes.
3. `vecten bootstrap --env prod`, with your own Azure login, registers the resource providers
   and creates the two resource groups, the state and backups accounts, a Key Vault per secret
   scope, a data-only blob writer role, the `deploy` and `plan` identities with their GitHub
   federated credentials and role assignments, and the GitHub environment `prod` with its
   variables. It finds the DNS zone in the subscription itself and refuses when the
   subscription holds none. It also gives you the data roles an operator needs, since Owner
   reads neither Key Vault secrets nor blobs.
4. `vecten secret set <NAME> --env prod --from-local` copies each secret the
   [connectors](connectors.md) read from the project's `.env` to Key Vault.
5. `vecten github push` commits and pushes, because CI deploys what GitHub holds.
6. `vecten deploy --env prod` dispatches the apply workflow from the laptop and follows it; the
   workflow runs Terraform, sets each server's admin password from Key Vault and ships every
   host.

`vecten user add-admin <firstname> --env prod` creates a warehouse login for a person who
administers it. It reaches the warehouse over the servers' public endpoint, which is closed by
default and opens at the next deploy once `database_public_cidrs` in the tfvars lists the
addresses you connect from. `vecten destroy --env prod` first takes a `pg_dump` of every database, and the
roles of every server, into the backups account, which outlives the environment; flexible
servers offer no deletion protection, and Azure keeps a deleted server's backups only days. The
rendered project's `docs/runbook.md` covers what bootstrap creates, secrets, shipping, the
network, admin access, restore and destroy.

## Cost

`vecten estimate --cloud azure --json` prints the approximate monthly hosting cost for a size
and profile from list prices in `germanywestcentral`, with the date they were read, 2026-11-30. Both components on
Postgres:

| Size | Standard profile | Minimal profile |
|---|---|---|
| small | $300 | $162 |
| medium | $432 | $285 |

Azure's smallest sizes cost more than AWS's: the VMs are D-series, which a new subscription has
quota for, rather than the burstable B-series, and each database server sits behind a private
endpoint billed by the hour. The `minimal` profile puts both components on one VM and one
server. Your own bill depends on region, traffic and what the connectors load; the command is
the estimate the project ships with, not a quote.

## Operating it

PostgreSQL clients verify the Azure Database for PostgreSQL Flexible Server hostname using
public root certificates. Vecten includes these roots in each host release. When backing
up an Azure-managed database, the VM agent mounts the same roots read-only for both
`pg_dump` (database contents) and `pg_dumpall` (roles).

[Operating a running platform](operations.md) covers shipping, issues and rollback; the
[admin panel](admin-panel.md) covers usage analytics; the rendered project's `docs/runbook.md`
covers restore and destroy for this cloud.

Back to the [docs index](README.md).
