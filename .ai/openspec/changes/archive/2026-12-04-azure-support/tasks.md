# Tasks

Each pull request branches from `release/0.2.0` and targets it. PRs 3–8 add `[Unreleased]`
changelog lines. AWS and Scaleway behaviour and tests stay as they are.

Shipped in [v0.2.0](https://github.com/vecten/vecten-open/releases/tag/v0.2.0).
The implementation references below identify the merged work for each group of tasks.

## Done

- [x] **Live tooling knows Azure** (#212): identity guard, isolated `az` login, redaction,
  combinations, cost estimate and leftover sweep.
- [x] **Spikes S1–S9**, notes in `spikes/`.
- [x] **Spec deltas** in `specs/` (this change).

## Storage seam and runtime provider

[#219](https://github.com/vecten/vecten-open/pull/219).

- [x] `ObjectStore` (`get`, `put`) in `vecten_shared` with `open_store(url)` by scheme: `s3://`
  (today's boto3 code, moved) and `az://<account>/<container>` (`azure-storage-blob`).
- [x] The dbt artifact sink and the built-commit read go through it; no other boto3 call for
  the bucket remains.
- [x] `AzureRuntimeProvider`: vault `<prefix>-<scope>`, `_` ↔ `-` in secret names, refusing
  a name with a lower-case letter or over 127 characters, `DefaultAzureCredential`; `PROVIDER_NAMES` gains `azure`; the provider contract tests run on
  it.
- [x] `azure-identity`, `azure-keyvault-secrets`, `azure-storage-blob` in `vecten-shared`,
  resolving against the pinned Airflow image's set (S7).

## Terraform root `terraform/azure`

[#220](https://github.com/vecten/vecten-open/pull/220).

- [x] The AWS file split, variables and outputs; `MODULE_ROOTS` gains `azure`; output parity.
- [x] Every resource tagged `vecten:project` and `vecten:env`, except the private DNS zone and
  its link; a tftest asserts both (S1).
- [x] Flexible Server in public-access mode, public access off, private endpoint; the opt-in
  toggles it in place with firewall rules (S1); `log_line_prefix` as a server configuration.
- [x] Admin password through `administrator_password_wo` and `value_wo` from one ephemeral
  password (S5).
- [x] One managed identity per host; role assignments with the blob-path and listing-prefix
  conditions (S2), including the host's first component prefix for Run Command output (S4).
- [x] `state` class `B_Standard_B2s`; `azurerm_provider = "4.81"` in `versions.toml`.
- [x] tftests: scope, shape, postgres, services, secrets, sizing.

## Control plane `vecten.deploy.azure`

[#221](https://github.com/vecten/vecten-open/pull/221), [#222](https://github.com/vecten/vecten-open/pull/222), [#224](https://github.com/vecten/vecten-open/pull/224), [#225](https://github.com/vecten/vecten-open/pull/225).

- [x] `bootstrap`: resource groups, state and backups accounts, five vaults (recovering
  soft-deleted ones), `deploy` and `plan` identities with federated credentials, the
  conditioned RBAC Administrator (S3), the conditioned state-lease role for `plan` (S6),
  Storage Blob Data Contributor on the environment group for `deploy` and the operator, the
  Vecten Blob Data Writer custom role (blob data actions only) in the boundary condition, the
  operator's other data roles, the DNS zone lookup (exit 3), the GitHub variables. Idempotent.
- [x] `ship` by managed Run Command: output blobs, polling the instance view, waiting for an
  earlier vecten command on the host, retrying while the host is not ready, rollback (S4).
- [x] `after_cloud_apply` resets admin passwords from their secrets; `guarded_resources`
  refuses a plan that deletes or replaces a Flexible Server.
- [x] `admin_connection` with `verify-full` against certifi’s public CA bundle; refuses without
  `database_public_cidrs`.
- [x] `final_snapshots`: write-only user-delegation SAS, `apply.py dump` through Run Command,
  blob paths printed; exit 4 and destroy nothing on failure.
- [x] `cloud_only_plans_refresh = False`; `held_state_lock` and the host-volume warning take
  per-cloud values.

## VM agent `AzureBackend`

[#223](https://github.com/vecten/vecten-open/pull/223), [#225](https://github.com/vecten/vecten-open/pull/225).

- [x] Instance-metadata token, Key Vault REST, Blob REST with block upload; the `dump`
  action; `METADATA_ADDRESSES["azure"]` and the `168.63.129.16` guard; `stack_env` for Azure
  with the `wasb` log settings (S7).
- [x] Python 3.9 standard library only; the Scaleway copy stays byte-identical.

## Scaffold and CLI surfaces

[#226](https://github.com/vecten/vecten-open/pull/226), [#227](https://github.com/vecten/vecten-open/pull/227).

- [x] `cloud = "azure"` in `answer`, `init`, `config.Cloud`, intake; default region
  `germanywestcentral`.
- [x] Templates `deploy/terraform/azure/`; workflows with `azure/login` pinned by commit and
  `ARM_USE_OIDC`, shaped by S8.
- [x] Runbook sections, restore by `pg_restore`, the dump's rate and manual path, the deploy
  identity's grant reach (S3); `knowhow`, `costs.toml`, `sizing.json` with VM families new
  subscriptions have quota for, or a quota step (S9).

## Docs

[#228](https://github.com/vecten/vecten-open/pull/228), [#252](https://github.com/vecten/vecten-open/pull/252).

- [x] `docs/deploy-azure.md`; cloud lists in README and the other docs; `docs/releasing.md`
  Azure destroy steps.

## Release

- [x] Updated the `shared/deploy` purpose to include AWS, Scaleway and Azure.

### Outstanding live verification

The 0.2.0rc1 laptop checks generated Azure projects for Postgres and Snowflake with
GitHub Actions workflows pinned to the release candidate.
The Azure and Snowflake Terraform roots passed initialization and validation, and local
dbt builds passed on Postgres and the Snowflake emulator.

Both deployed runs are still due. The [live-check ledger](../../../../../scripts/live/ledger.toml)
tracks `azure-postgres` and `azure-snowflake` separately. Their `v0.1.0` entries are
placeholders for combinations never run through the release tooling. Follow [One combination, start to finish](../../../../../docs/releasing.md#one-combination-start-to-finish)
for each deployed run. On `azure-postgres`, also complete the
[Azure restore rehearsal](../../../../../docs/releasing.md#azure-restore-rehearsal).
[Finish](../../../../../docs/releasing.md#finish) gives the conditions for updating the ledger.
