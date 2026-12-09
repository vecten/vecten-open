# Azure as a third cloud

Status: approved by the maintainer on 2026-11-27; updated with the spike results on
2026-11-30 ("Spike results" below). Decisions marked **(maintainer)** were
made by the maintainer; decisions marked **(design call)** are this document's and can be
overruled. Research notes, sandbox setup and the inventory of cloud-specific code are in
`.ai/plans/2026-11-27-azure-support-research.md` (local, not committed).

## Intent

A client of the maintainer runs on Azure and needs Vecten Open there, with a Postgres
warehouse and with Snowflake **(maintainer)**. "Supported" means the same as for AWS and
Scaleway: every requirement in `shared/deploy` holds on Azure, or carries an Azure clause
that says what replaces it and why, the way Scaleway's clauses do today. Target: 0.2.0.

### Goals

- `azure-postgres` and `azure-snowflake` pass the release live checks in the Azure sandbox,
  as the AWS and Scaleway combos do.
- An operator with Owner on one Azure subscription can go from `init --cloud azure` to a
  running environment with the same commands and runbook shape as on AWS.
- CI holds no long-lived Azure credential: GitHub OIDC with federated credentials, as on AWS.
- No VM holds a long-lived key: each VM signs with its own managed identity.

### Non-goals

- Azure Bastion, Private Link to the laptop, or any paid tunnel. If Bastion is ever offered,
  it is outside the Open repository; the edition boundary allows exactly three Enterprise
  extensions and Open docs name no other edition, so it is not part of this change
  **(maintainer, Bastion as a non-Open option)**.
- Azure Database for PostgreSQL elastic clusters, Azure SQL, Synapse or Fabric as warehouses.
- Entra ID as the sign-in provider for people: it already works through the existing OIDC
  login and is unrelated to deploying on Azure.
- Moving an existing environment between clouds.

### Anti-goals

- An Azure path that works only in the sandbox: one that needs tenant-level rights, an app
  registration, or Owner for CI. An operator needs Owner on the subscription, as an AWS
  operator needs account admin; CI never holds it.
- Weakening the AWS or Scaleway paths to make the abstraction fit. Existing behaviour and
  tests stay as they are; new seams get an S3 implementation that is today's code.
- A second set of images. The published `vecten-airflow` and `vecten-mcp` images stay
  cloud-agnostic and serve all three clouds.

## Decisions taken

| Question | Decision |
|---|---|
| Ship | Push through Azure Run Command, like SSM on AWS **(maintainer)** |
| Admin access | Opt-in public endpoint with an address allow-list, like Scaleway **(maintainer)** |
| Final snapshot on destroy | Logical dump on the setup host into a backups container that outlives the environment **(maintainer, option B)** |
| Cloud libraries | Azure SDKs in the CLI and the runtime packages; plain REST in the VM agent **(maintainer, on the design's recommendation)** |
| Sandbox region | `polandcentral` **(maintainer)** |
| Sandbox DNS | A test domain bought in Azure (App Service Domain), zone in Azure DNS **(maintainer)** |

## Approaches considered

**Ship.** Run Command push (chosen) keeps the AWS shape: the CLI uploads the bundle, tells the
VM to run the agent, and reads the result. A pull watcher like Scaleway's would work on any
cloud, but Azure has a run-command API, so a watcher would be extra moving parts with no
benefit.

**Admin access.** An opt-in public endpoint (chosen) costs nothing and has a proven path on
Scaleway. Bastion costs about $140 a month per environment. Tunnelling through Run Command
is not possible: Run Command executes scripts and carries no streams.

**Final snapshot.**
- (A) The Azure Backup vault keeps backups up to ten years. Its generally available version
  stores `pg_dump` files and restores only to files. The version that restores to a server
  is in preview. Soft delete on the vault fights recycled sandboxes.
- (B, chosen) Our own `pg_dump` into Blob Storage works on every tier, has no expiry and
  uses no preview feature.
- (C) Relying on Azure's "revive dropped server" window (about five days) breaks the spec.

**Postgres networking.**
- (1) A VNet-integrated server (delegated subnet) is private from the start. Azure fixes the
  network mode at creation, so such a server can never open a public endpoint, and
  `database_public_cidrs` could never be honoured.
- (2, design call) A server in public-access mode with public network access disabled and a
  private endpoint in the VNet. Opting in enables public access with firewall rules for the
  listed ranges, and clearing the opt-in disables it again, matching the spec's opt-in and
  opt-out scenarios. To be proved by spike S1.

**Secrets store layout.**
- One vault per environment would need a role assignment per secret to separate scopes, and
  every `vecten secret set` would have to create one.
- (design call) One vault per scope: `platform`, `mcp`, `deploy`, `admin`, `setup`. A VM's
  identity gets read on its scope's vault. Vaults cost nothing; operations are billed.

**Bucket layout.**
- A container per prefix would make the per-VM rule a plain role assignment, but it would
  change every key's shape (`platform/dbt/built_commit` becomes container `platform`, blob
  `dbt/built_commit`).
- (design call) One container with the same key layout as the S3 bucket on the other clouds,
  with prefix rules expressed as Azure ABAC conditions on blob path. To be proved by spike S2;
  if the conditions cannot express a rule, fall back to containers per prefix.

**Libraries.** SDKs (chosen) give us the credential chain (managed identity, `az` login, CI's
OIDC) and long-running-operation polling. Plain REST would mean re-implementing the
credential chain, which is the hardest part. The VM agent stays REST because it must run on
the system Python with the standard library only.

## How it works

### Accounts and identities

`vecten bootstrap --env <env>` runs on the laptop with the operator's `az login`, who needs
Owner on the subscription. It is safe to run again, like the other clouds' bootstrap. It
creates:

- **Resource groups.** An environment group holding everything Terraform creates and the
  five vaults. A state group holding the state storage account and the two CI identities.
  The state group survives `destroy`.
- **State storage account.** Private, versioned, TLS 1.2, shared-key access disabled, so
  every access goes through Entra ID. It has one container, `tfstate`, for Terraform's
  `azurerm` backend, locked by blob lease. Account names are global, 3–24 lowercase letters
  and digits, so the name is derived from a hash of subscription, project and environment
  **(design call)**.
- **Backups storage account**, in the state group, with a `backups` container for the final
  dumps. Blob soft delete and versioning are on. Neither CI identity holds any role on it,
  so a compromised workflow can neither read nor delete a dump **(design call)**.
- **Operator access.** Owner grants no data access on Azure: it cannot read Key Vault
  secrets in RBAC-mode vaults or blobs in an account with shared keys disabled. Bootstrap
  therefore assigns data roles to the principal running it, as Scaleway's bootstrap records
  `operator_principal` and grants it the bucket:
  - Key Vault Secrets Officer on the five vaults.
  - Storage Blob Data Contributor on `tfstate`, and on the environment group for the
    environment's container.
  - Storage Blob Data Contributor and Storage Blob Delegator on the backups account, so
    `destroy` can mint the dump SAS.
  
  A second operator gets the same roles by running bootstrap themselves, which is safe to
  rerun. Bootstrap does not remove an earlier operator's roles; the runbook says how to
  remove them **(design call)**.
- **Five Key Vaults**, one per scope. RBAC authorisation, soft delete at the 7-day minimum,
  purge protection off. Vault names are global and at most 24 characters: a 14-character
  hash prefix plus `-<scope>` **(design call)**. If a vault of that name is soft-deleted,
  bootstrap recovers it rather than failing. `destroy` leaves the vaults, as the other
  clouds' secrets stores outlive `destroy`. The live-tooling sweep purges them when a sandbox
  is recycled.
- **Two user-assigned managed identities**, `deploy` and `plan`, with GitHub federated
  credentials. `deploy` trusts `repo:<owner>/<repo>:environment:<env>`. `plan` trusts pull
  requests and the default branch, the subjects the AWS plan role trusts. No app
  registration and no tenant-level object is created.
- **Role assignments for `deploy`:**
  - Contributor on the environment group.
  - Role Based Access Control Administrator on the environment group, constrained by an ABAC
    condition to assigning only the data-plane roles hosts need (Key Vault Secrets User and
    Officer, Storage Blob Data Reader, and the Vecten Blob Data Writer role below) to service
    principals. This is the
    Azure counterpart of the AWS permissions boundary.
  - Key Vault Secrets Officer on the five vaults.
  - Vecten Blob Data Writer on `tfstate`, and Storage Blob Data Contributor on the
    environment group, so CI can upload bundles to the environment's container
    (Contributor carries no data access).
  - DNS Zone Contributor on the zone.
- **Role assignments for `plan`:** Reader on the environment group, and Vecten Blob Data
  Writer on `tfstate` conditioned to the environment's state blobs (spike S6).
- Neither CI identity holds Storage Blob Data Contributor on `tfstate`, which would let a
  workflow delete the state container; the state account also keeps deleted containers for
  seven days.
- **DNS zone lookup.** Bootstrap finds the Azure DNS zone named by `dns_zone` in the
  subscription, as Scaleway's bootstrap finds the project holding it. It records the zone's
  resource group in `cloud_ids` and exits 3 naming the zone when none exists.
- **GitHub variables.** `AZURE_CLIENT_ID` (deploy) as an environment variable;
  `AZURE_TENANT_ID`, `AZURE_SUBSCRIPTION_ID` and the plan client ID as repository variables.
  No GitHub secret holds an Azure credential.

**Vecten Blob Data Writer.** Bootstrap defines this custom role once per subscription: the
blob data actions (read, write, delete, append, move) and reading the container, nothing else.
Storage Blob Data Contributor also carries deleting and reconfiguring the container, which are
control-plane actions no ABAC condition limits, so a host holding it could delete every other
host's prefix with the container (found in review of the Terraform root; decided by the
maintainer on 2026-11-30).

Terraform creates one **user-assigned managed identity per host** and assigns it:

| Host | Role | Scope |
|---|---|---|
| Every host | Key Vault Secrets User | its scope's vault |
| Every host | Vecten Blob Data Writer | the environment container, limited by ABAC to its component prefix |
| Every host | Storage Blob Data Reader | `bundles/<host>/` |
| MCP host | Storage Blob Data Reader | `platform/dbt/built_commit`, `build_finished_at` and `built_relations.json`, as on AWS |
| Setup host | Key Vault Secrets User | the `setup` vault |
| Setup host | Key Vault Secrets Officer | each generated secret it creates, writes and reads back |

The setup host's generated secrets are pre-created by Terraform as shell secrets, as
Scaleway's are, because a role assignment at secret scope needs the secret to exist. No VM
reaches `deploy` or `admin`.

### Terraform root `terraform/azure`

The same file split as the other roots: `bucket`, `dns`, `hosts`, `locals`, `network`,
`outputs`, `postgres`, `variables`, `versions`, `secrets`, `iam`, `modules/host` and
`modules/postgres`. Same variables as AWS, plus the Azure ids bootstrap records. Same
outputs, the same names and types:

- `instance_id` is the VM's resource ID.
- `bucket` is the URL of the environment container (`az://<account>/<container>`)
  **(design call)**.
- `secret_prefix` is the vault-name prefix.
- `postgres.master_secret` is the name of the `SETUP_<KEY>_ADMIN_PASSWORD` secret, as on
  Scaleway.

**Network.** A VNet with a host subnet and a private-endpoint subnet. The NSG admits 80 and 443
only, never 22. Each VM has a static Standard public IP.

**VMs.** Ubuntu LTS. cloud-init (`custom_data`) installs Docker, the pinned Compose and buildx
plugins, `python3`, the Postgres 17 client, the boot unit and the certbot renew timer,
mirroring the AWS user data. The agent is not embedded: it arrives in the bundle, as on AWS,
so there is no second byte-identical copy to keep. Certificates come from Let's Encrypt
through the existing certbot path.

**Postgres.** Flexible Server, Postgres 17. The `state` instance uses the cheapest Burstable
class that holds the state databases' connections: B2s, since B1ms admits 50 connections and
the state budget is 100. The `warehouse` instance follows
the sizing tiers. Further settings:
- Automated backups kept 7 days, with point-in-time restore.
- Storage auto-grow on, as on AWS.
- Encryption at rest is Azure's default.
- `log_line_prefix` set with `%u` and `%a` through server configuration; Azure accepts it
  without a restart (S1).
- Networking per approach (2) above.

**Admin password.** Generated by an ephemeral `random_password` and written through write-only
arguments to the server and to its `SETUP_*` secret, as on Scaleway. After each apply
`deploy` resets the server's admin password from the secret through the Azure API, so the
secret stays the truth. The arguments are `administrator_password_wo` and `value_wo`, each
with a `_wo_version`, in `azurerm` 4.81 (S5).

**Deletion protection.** Azure offers none on Flexible Server, and resource locks need rights
the deploy identity must not hold. So `guarded_resources` holds the Flexible Server type, and
`deploy` refuses a plan that deletes or replaces an instance, as on Scaleway **(design call)**.
This replaces an earlier suggestion of a `CanNotDelete` resource lock. A lock would need
either a custom role giving CI lock rights, which lets CI lift its own guard, or an operator
step after every first apply. Azure therefore follows the Scaleway clause, and
`lift_protection` only has the bucket to release.

**DNS.** A records in the Azure DNS zone, TTL 60, for `airflow.<domain>`, `mcp.<domain>` and
the service hostnames.

**Tests.**
- Add `azure` to `MODULE_ROOTS`.
- tftest files matching the AWS set: scope, shape, postgres, services, secrets, sizing.
- Output parity with the shared list.
- Provider pins in `versions.toml` (`azurerm_provider`).

### Ship

`ship_hosts` keeps the AWS order and structure.

1. Upload the bundle to `bundles/<host>/<commit>.tar.gz` in the environment container.
2. Create a managed Run Command (the v2 `runCommands` resource) on the VM. Its script takes
   a token for the VM's own identity from the instance metadata service, downloads the
   bundle with `curl`, unpacks it into `/opt/vecten/releases/<commit>` and runs `python3
   <release>/.vecten/ship/apply.py ship`. Output and error go to blobs, so the CLI reads the
   full stderr and the `vecten agent` lines as it does on AWS, without Run Command's
   4 KB inline limit.
3. Poll the command's instance view until it finishes, within the same windows as on AWS
   (1,800 s for the command, retries while the VM agent is not yet ready).
4. Poll each component's URL, and on failure run `apply.py rollback` the same way.

### VM agent

Add an `AzureBackend` to `apply.py`, standard library only:

- **Token.** From instance metadata (`169.254.169.254`, header `Metadata: true`, the host
  identity's client id), cached until shortly before expiry.
- **Secrets.** Key Vault REST: get, set, list.
- **Objects.** Blob REST: get, put; put uses block upload for large dumps.

`METADATA_ADDRESSES["azure"] = "169.254.169.254"`. The extension-service guard also drops
`168.63.129.16`, Azure's host endpoint. `stack_env` sets `VECTEN_PROVIDER=azure`, the
artifact URL and the log folder in the Azure form.

### Runtime packages

- **`vecten_shared.provider.azure`.** `AzureRuntimeProvider`, registered like the AWS and
  Scaleway ones. It signs with `DefaultAzureCredential` and reaches Key Vault through
  `azure-keyvault-secrets`. Secret `NAME` in scope `s` is stored in vault `<prefix>-<s>` as
  `NAME` with `_` replaced by `-`. The mapping is reversible because secret names are
  `[A-Z0-9_]`.
- **Storage seam.** A small object-store interface in `vecten_shared` with two
  implementations chosen by URL scheme: `s3://`, today's boto3 code moved, and `az://`,
  `azure-storage-blob`. `vecten_platform.dbt.artifacts` (`S3Sink`) and
  `vecten_shared.osi.revision` (`_read_dbt_record`) go through it. No call site keeps a
  direct boto3 call.
- **Airflow task logs.** Use Airflow's Blob handler (`wasb`) with the platform VM's managed
  identity, writing under `platform/logs`. This needs the Microsoft Azure provider in the
  pinned Airflow image; the image's default provider set includes it, to be confirmed in
  spike S7. If the handler cannot write under a prefix, logs go to their own container and
  the platform-stack spec says so.
- **Dependencies** **(design call)**.
  - `vecten-shared` depends on `azure-identity`, `azure-keyvault-secrets` and
    `azure-storage-blob` unconditionally, as it does on `boto3`. An optional extra was
    considered. The images would install it anyway, so it would only spare AWS and
    Scaleway laptops about 10 MB, at the cost of lazy imports, an "extra not installed"
    error path and a second install step for every Azure user.
  - The Airflow image resolves these against what its upstream image installs, as it does
    boto3.
  - The CLI does not take the per-service management packages (`azure-mgmt-compute` and
    the like are large). It calls Azure Resource Manager's REST API through `azure-core`'s
    pipeline and long-running-operation poller, signed by `azure-identity`. That covers Run
    Command, Postgres admin-password reset, role assignments, resource groups, vaults and
    the DNS zone lookup.
  - The import-independence rule is unaffected: all of this sits in `vecten_shared` and the
    CLI.

### CLI control plane `vecten.deploy.azure`

It implements the `ControlPlane` protocol:

- `check_login` uses `az account show` or the SDK credential and names the subscription.
- `terraform_env` passes `ARM_*` (OIDC in CI, the CLI login on the laptop).
- `backend_config` names the account, the container and the key.
- `cloud_only_plans_refresh` is false if the plan identity cannot read every resource
  (Key Vault secret values) **(design call)**.
- `admin_grants = ("azure_pg_admin",)`. The MCP's admin-role list already names it.
- `require_admin_access` refuses without `database_public_cidrs`, as on Scaleway.
- `admin_connection` connects to the public endpoint with `sslmode=verify-full` against the
  public certificate authorities Azure's certificates chain to.
- `after_cloud_apply` resets the admin passwords from their secrets, and on the first deploy
  after the opt-in is cleared confirms no public access remains.
- `held_state_lock` and the host-volume warning drop their AWS-only literals (`s3://`,
  `aws_instance`) in favour of per-cloud values.

### Final dump on destroy

`final_snapshots` on Azure, for each Postgres instance in the outputs:

1. The CLI, under the operator's login (`destroy` runs from the laptop), mints a
   user-delegation SAS on the `backups` container. It allows create and
   write only, for blobs under `<project>/<env>/<timestamp>/`, and expires in a few hours.
2. The CLI runs `apply.py dump` on the setup host through Run Command and passes the SAS as
   a protected parameter, which Azure does not log.
3. The agent runs `pg_dump -Fc` for each database on the instance (`warehouse`, `airflow`,
   `mcp_state` as present) with the master credential, from the pinned Postgres image, and
   streams each dump to Blob. It also writes `<instance>-roles.sql` with `pg_dumpall
   --roles-only --no-role-passwords`: a database dump carries no roles while its grants name
   them, such as the people's roles the MCP creates (found while writing the runbook; Azure
   withholds passwords from a non-superuser, so the roles come back without them). No VM
   identity holds a lasting right on `backups`; the SAS can neither read nor delete.
4. The CLI reads back each blob's size and prints the blob paths as the snapshot
   identifiers. There is no expiry date to report.

If the setup host does not answer or a dump fails, `destroy` exits 4, naming the instance,
and destroys nothing, unless `--delete-data <env>` is given. Run Command's timeout bounds the
size of warehouse this can dump; spike S4 measures throughput, and the runbook states the
limit and the manual path above it.

The runbook's restore section: create a server (or let `deploy` create one), then
`pg_restore` each dump through the admin endpoint. The deploy spec gains an Azure clause:
the final snapshot is a logical dump, and restore is `pg_restore` rather than a point-in-time
or snapshot restore.

### Scaffold, CLI surfaces, docs

- `cloud` accepts `azure` in `answer`, `init`, `config.Cloud`, `scaffold/params.py` and
  intake.
- Default region `germanywestcentral`, the counterpart of AWS's `eu-central-1`, with the
  live checks passing `--region polandcentral` **(design call)**.
- Templates `deploy/terraform/azure/` and workflows with `id-token: write` and the IDs as
  variables: `vecten` and Terraform (`ARM_USE_OIDC`) each ask GitHub for a fresh token, so no
  `azure/login` step is needed (S8).
- The Azure runbook sections, including restore.
- `knowhow/cloud.md`, `costs.toml` (for `estimate`), `domain.md`, and `sizing.json` entries.
- `docs/deploy-azure.md`; the cloud lists in the other docs and in README.

### Live tooling

- **`scripts/live/access.py`** learns `az`: the identity probe against `allow.toml [azure]`,
  an isolated `AZURE_CONFIG_DIR`, and `ARM_*` for Terraform from `livecheck.json`.
- **`combos.py`** gains `azure-postgres` and `azure-snowflake`.
- **`cost.py`** gains Azure estimates and a leftover sweep that also purges soft-deleted
  vaults.
- **`filemap.toml`** maps the Azure paths.
- `docs/releasing.md` gains the Azure one-time setup step.

## Spec changes

- **`shared/deploy`**
  - Supported clouds become three, and the providers list gains `azure`.
  - Ship gains the Run Command clause.
  - Environment shape: OIDC on Azure.
  - Per-VM scoping is stated for Azure, with vaults per scope and ABAC on blob paths.
  - Admin access gains the Azure clause (opt-in endpoint, `verify-full`, SCRAM).
  - Backups and final snapshot gain the Azure clause (logical dump, `pg_restore`, guarded
    plans instead of deletion protection).
  - Secrets never in state: Azure follows the Scaleway clause.
  - Sizing tiers name the Azure state class.
  - Per-cloud services lists Azure's.
  - Log line prefix: Azure gets AWS's clause or Scaleway's, per spike S1.
  - The built commit sits at `platform/dbt/built_commit` on all three clouds.
- **`shared/edition-boundary`.** Open includes deployment to AWS, Scaleway and Azure.
- **`cli/cli-lifecycle`.** `answer cloud` accepts `azure`. `bootstrap` gains its Azure
  sentence and the DNS-zone scenario. `estimate` lists three clouds.
- **`cli/scaffold`.** `cloud` is `aws`, `scaleway` or `azure`, with an Azure render scenario.
- **`platform/platform-stack`.** Task logs on Azure. The provider reads Key Vault. The
  storage seam replaces "S3 on both clouds".

The spec deltas are written as the first implementation step, in this change folder, before
any code, per AGENTS.md.

## Spikes before building (Azure sandbox)

| # | Question | Decides |
|---|---|---|
| S1 | Flexible Server in public-access mode with a private endpoint: can Terraform toggle public access and firewall rules in place without replacing the server? Does Azure accept `log_line_prefix`? | Postgres networking; log clause |
| S2 | Do ABAC conditions on blob path enforce each prefix rule, including the MCP host's single-blob read? | One container or containers per prefix |
| S3 | Can the subscription Owner create the constrained RBAC Administrator assignment, and does Terraform under `deploy` succeed in assigning only the allowed roles? | The boundary design |
| S4 | Managed Run Command: output to blobs, timeout ceiling, concurrency per VM, `pg_dump` throughput to Blob | Ship and the dump's size limit |
| S5 | `azurerm` write-only password arguments at the pinned version; Key Vault `value_wo` | Secrets never in state |
| S6 | The narrowest role that lets `plan` take the `tfstate` lease; whether Reader can refresh every resource | Plan identity; `cloud_only_plans_refresh` |
| S7 | Does the pinned Airflow image ship the Microsoft Azure provider, and does the `wasb` handler write under `platform/logs` with a user-assigned identity? Can containers on the Docker bridge reach instance metadata? | Task logs; runtime credential |
| S8 | GitHub OIDC session length under `azure/login` for jobs longer than an hour | Long ships and applies in CI |
| S9 | Burstable classes and quota available to the sandbox subscription in `polandcentral` | Sandbox sizing |

Each spike lands as a note in this folder with commands and results. A spike that fails
changes this design before the corresponding step is built.

After the spikes, the results go to the maintainer before the spec deltas are written. S2
and S7 have fallbacks stated above, and the builder may take them. S1 and S3 have none that
keeps the security model: the candidates are an always-public server, admin SQL run through
Run Command, CI with unrestricted role-assignment rights, or host identities moved into
bootstrap. If either fails, work stops for the maintainer's choice.

## Spike results

The notes are in `spikes/`. Every spike passed or was answered; none took a fallback. What
they change:

- **S1.** The opt-in and opt-out are in-place updates of the server, and `log_line_prefix` is
  accepted, so Azure takes AWS's log clause. Private DNS zones and their links drop tag names
  holding `:`, so they are the one exception to the `vecten:` tag contract.
  `admin_connection` uses `verify-full` against the system's public CAs (DigiCert Global
  Root G2).
- **S2.** One container with ABAC conditions on blob path; listings are bound by the
  request's `prefix`, so a host lists only inside its own prefix.
- **S3.** The constrained RBAC Administrator works. Bootstrap writes the condition before
  Terraform creates the host identities, so it cannot name them, and the deploy identity can grant the four data roles inside its group to any
  service principal of the tenant; the spec and the runbook say so.
- **S4.** The Run Command's output and error blobs are written by the host's identity, so
  they go under the host's first component's prefix (as Scaleway's status object does) and
  need no extra prefix rule. The `PUT` does not wait, so the CLI polls the instance view;
  timeouts past 90 minutes are honoured; several commands run on one VM at once, so the CLI
  keeps one ship or dump per host. `pg_dump` into Blob ran at about 40 MB/s of database on
  the smallest server.
- **S5.** Azure follows Scaleway's write-only clause.
- **S6.** The plan identity is Reader on the environment group plus blob write on `tfstate`,
  conditioned to the environment's state blobs and listings under their key; the spike used
  Storage Blob Data Contributor, and bootstrap grants the same data actions through the
  writer role. The `azurerm` backend locks by leasing the state blob, so that identity can
  also overwrite the state; versioning keeps it recoverable. Reader cannot refresh Key
  Vault secrets, so `cloud_only_plans_refresh = False`.
- **S7.** The pinned Airflow image carries the Microsoft Azure provider; `wasb` writes under
  `platform/logs`; containers reach instance metadata.
- **S8.** Terraform under `ARM_USE_OIDC` outlives a 75-minute job, and so does `az`'s cached
  ARM token; `az` cannot get a token for another resource that late. In CI, `vecten` signs
  in with a fresh GitHub token for each Azure token (`ClientAssertionCredential`) rather
  than through `az`. GitHub's immutable subject is the default for new repositories, so
  federated credentials cover both subject forms.
- **S9.** New subscriptions have no B-series v2 VM quota. PR 7 picks VM families with quota
  or the runbook asks for B-series quota first.

## Accepted differences from AWS

- **Airflow's own keys.** On AWS the platform host may create the Fernet, JWT and admin
  secrets but not rewrite them. Key Vault has no create-only right, so on Azure the platform
  host holds Key Vault Secrets Officer on those placeholders and could rewrite them. It already
  reads them, so a rewrite gains it nothing but breaking its own Airflow.
- **Implicit resources.** The OS disk of each VM and the network interface of each private
  endpoint are made by Azure, not declared; in the sandbox (2026-11-30) Azure copied the
  parent's tags onto both, and they sit in the environment's resource group either way.
- **DNS records** carry no tags (record sets hold metadata, and they sit in the zone's own
  group); Terraform's destroy removes them.

## Order of work

1. **Live tooling knows Azure**, so the agent can run spikes and checks with the sandbox
   credentials.
2. **Spikes** S1–S9.
3. **Spec deltas.**
4. **Storage seam and `AzureRuntimeProvider`.** Everything stays green on AWS and Scaleway.
5. **`terraform/azure`** with tests.
6. **`vecten.deploy.azure`:** bootstrap, provision, ship, admin, destroy with dumps.
7. **VM agent `AzureBackend`.**
8. **Scaffold, workflows, versions pins, runbook, knowhow, costs, sizing.**
9. **Docs**, and the releasing.md setup step.
10. **0.2.0 live checks** on `azure-postgres` and `azure-snowflake`.

## Left to the builder

- Resource naming within the rules above; exact hash lengths.
- Azure VM and Postgres classes per tier, matched to the AWS tiers' memory and cores, and
  the connection budgets from Azure's published limits.
- How the shell secrets for generated credentials are created (placeholder value or tag).
- Whether the Run Command script fetches the bundle with `curl` and an instance-metadata
  token, or with a read SAS the CLI mints.
- Module layout inside `vecten.deploy.azure`, following `deploy/aws`.

## Risks

- **Size.** About the size of the Scaleway work: a deploy module of 2–3k lines, about 1.3k
  lines of Terraform with 1.7k of tests, the agent backend, the runtime seam and the
  scaffold. It touches all four packages.
- **The client's tenant.** The maintainer is an Azure admin there, so Owner on a
  subscription is available. Still to check before the client's first deploy:
  - Azure Policy rules that ban public IPs on VMs, public network access on managed
    services (which removes the opt-in admin path), or purge-protection-off vaults; and any
    lists of allowed regions or sizes.
  - Whether the DNS zone sits in the deploy subscription, since bootstrap looks only there.
  - The warehouse size, against the dump's time limit.
  
  The design already avoids shared-key access.
- **The dump.** A logical dump of a large warehouse is slow and has a size ceiling that a
  snapshot does not. The runbook must say so plainly.

## Review outcomes (2026-11-30)

The maintainer's review of the stack led to these changes, each in the PR that owns the code:

- **One ship or dump per host (#218, #224).** A lease on `locks/<host>` in the environment's
  container holds the host from before the bundle upload or the dump through the health poll
  and any rollback; a renewal thread keeps it, and it lapses within a minute of a dead holder.
  Listing the VM's commands first left a gap two callers shared. Run Command names carry a
  random suffix. Azure answers a create over a leased blob with `LeaseIdMissing` (412), which
  the sandbox showed and the fake now mirrors.
- **A VM's secret listing (#219).** A vault that refuses a VM's identity is skipped, since that
  identity reads only its own scopes; the operator's listing reports the refusal.
- **Storage (#220, #222, #226).** `deploy` reads each server's storage and the module asks for
  the larger of that and the tier's, replacing `ignore_changes` on `storage_mb`.
- **Group ownership (#221, #228).** Groups carry `vecten:role`; bootstrap refuses, before any
  write, a group whose tags name another project, environment or role, or carry none, and an
  environment ending in `-state`. The live-check teardown checks tags and contents before
  deleting a group.
- **Public access (#222).** Only an explicit `Disabled` proves a server private.
- **Restore (#226).** The runbook restores every database a project's final dump holds, by its
  real dump name; both restore paths still await the live-check rehearsal.
- **Estimate (#227).** Each cloud's figures carry their date, and `minimal` with one component is
  priced at the minimal VM on every cloud.
- **Second round.** Group names carry a hash of subscription, project and environment, and
  bootstrap re-reads a group's owner at the write; the storage lookup lists servers in the
  environment group instead of reading the outputs blob, which the plan identity cannot; a ship
  that lost its claim rolls nothing back, and the rollback script refuses unless the VM still
  runs the failed release; the runbook replays each server's roles as the login it names; the
  live checks rehearse the restore before cleanup and purge only verified vaults.
- **Third round.** Azure ignores `If-None-Match` on a resource group's PUT (probed on the
  sandbox: a second conditional create overwrote the tags), so bootstrap's guarantee is narrowed
  to names only the environment itself derives. Each ship records a unique invocation in
  `/opt/vecten/ship-invocation` on the VM, and its rollback runs only while that file and
  `current` still name this ship. The runbook's `provisioner` replay connects to `warehouse`.
  The release rehearsal pushes before each deploy.
