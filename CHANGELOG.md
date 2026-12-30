# Changelog

The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the versions
follow [Semantic Versioning](https://semver.org/); in the 0.x series a minor release may break.

## [Unreleased]

### Added

- The platform and MCP runtimes can read secrets from Google Secret Manager and keep build
  records in Cloud Storage, a first part of Google Cloud support; `init` does not offer it yet.
- The configuration knows BigQuery as a warehouse: its project and location per environment, and
  the Google credentials that reach it. It is a first part of BigQuery support, refused until the
  rest is there.
- `terraform/gcp` is the Terraform module for a Google Cloud environment.
- The Google Cloud part of `vecten bootstrap`: the project's APIs, state bucket, GitHub sign-in,
  service accounts and their roles.
- The Google Cloud parts of `deploy`, `user add-admin` and `destroy`, which backs every database
  up before it removes anything. `init` does not offer Google Cloud yet.
- `vecten ship` reaches Google Cloud: each VM pulls its release and reports back, as on Scaleway.
- The agent on the VMs knows Google Cloud: it reads secrets and releases with the VM's own
  accounts, and keeps every container off the address that hands out the VM's credentials.

### Changed

- `GOOGLE_CREDENTIALS_JSON`, `MCP_GOOGLE_CREDENTIALS_JSON` and `DEPLOY_GOOGLE_CREDENTIALS` are now
  reserved secret names, whatever the warehouse. Before upgrading a project that declares a secret
  under one of them, rename it in the declaration and the code that reads it, and store its value
  again with `vecten secret set`; otherwise its configuration no longer loads.
- Syncs read and write JSON with `simplejson` instead of `orjson`, which has known security
  advisories (one critical) and no fixed release. Loaded values stay the same. `orjson` still gets
  installed with `dlt` but is not used; setting `DLT_USE_JSON=orjson` brings it back.

### Fixed

- On Scaleway, shipping a commit again replaced the bundle its rollback needs, so a ship that
  turned out unhealthy was rolled back to itself. The earlier bundle now goes back first. A ship
  that an error or a cancelled run ends early also puts the last good release back.
- On Scaleway, a rejected ship took whichever release the VM went back to as the last good one,
  even one that had failed its health check. It now returns the VM to the last release found
  healthy.
- On Azure and Scaleway, DAG code could replace Airflow's encryption and sign-in keys, because the
  platform VM was allowed to write them. `vecten ship` now generates them. In an existing
  environment, the next `vecten deploy` takes that right from the VM on Azure, and on Scaleway
  `vecten bootstrap --env <env>` does, run once. Existing keys stay as they are.
- `vecten destroy` refuses, before it takes a snapshot, when the Terraform state holds a database
  the stored outputs do not name, as after an apply that stopped partway. On every cloud it
  deleted that database without a final snapshot.
- `database_public_cidrs` refuses `/0` however it is written (`0.0.0.0/00` was accepted), and
  refuses IPv6 ranges, on AWS, Azure and Scaleway.
- Two MCP servers running at once no longer rotate the `impersonator` password together,
  which could leave the stored password different from the database's.
- Claude Code can sign in to the MCP: a client metadata document that registers an
  `http://localhost` redirect may now use the port it picks at sign-in, as one that registers
  `127.0.0.1` already could ([#288](https://github.com/vecten/vecten-open/issues/288)).
- On the laptop stack, MCP clients reach the server at `https://mcp.localhost:8443/mcp`: every
  request after sign-in was refused with 421, because NGINX dropped the port the server's host
  check requires. NGINX now sends the configured host, port included, whatever form of it the
  client wrote ([#290](https://github.com/vecten/vecten-open/issues/290)).
- Airflow's sign-in page answers 503 when the OpenID Connect provider's metadata names another
  issuer, under authlib 1.10 as before; it answered 500.

## [0.2.1] - 2026-12-09

### Added

- Wheels and images carry signed build provenance, and images an SBOM;
  [SECURITY.md](SECURITY.md#verifying-a-release) shows how to verify them.

### Fixed

- `vecten group add-member` and `remove-member` accept a person's email address as well as a
  principal ID in the selected environment.
- On Azure, `vecten deploy` straight after `vecten github push` no longer fails when the plan
  the push started holds the state lock: at `terraform init` while it creates a new
  environment's empty state, or at `terraform apply` before it has written its lock ID.
- The first ship of a new environment waits up to two minutes for the setup host's new grant on
  a database master secret, instead of failing while the cloud applies it.
- When a PostgreSQL warehouse's certificate is refused, the MCP says why: a certificate that
  does not name the host points at `host` under `[warehouse]`, and one no trusted CA signed
  points at `deploy/warehouse-ca.pem`.
- On Scaleway, deploy, ship and destroy refuse with exit 4 when the project holds several
  database instances of one name, naming each one's ID and status, instead of acting on the
  first. `destroy` refuses before taking any final snapshot. The runbook says how to clear the
  duplicates.
- A failed Terraform step shows error lines that name a private network, and says how many
  lines it withheld because they may hold a secret.

### Security

- Deployed PostgreSQL clients verify server certificates during setup, runtime and admin
  access. The updated CLI ships the CA for each managed instance with its runtime.
- Before upgrading a self-managed PostgreSQL warehouse, set `host` under `[warehouse]`
  in `vecten.toml` to a name on its server certificate. If the warehouse uses a private
  CA, add its public PEM certificates to `deploy/warehouse-ca.pem`. Commit these changes
  before running `vecten ship --env <env>`. Self-managed warehouses always require
  hostname verification (`verify-full`). If the endpoint cannot match the certificate,
  update the endpoint or reissue the certificate before upgrading.
- The VM agent removes the obsolete NGINX Airflow password file on ship, boot and rollback.
  Airflow continues to use its own sign-in.
- The platform requires semver 3.1.3 or later and the lock pins 3.2.0, which fix the
  regular-expression denial of service in GHSA-3qgw-g8j9-rcg4 that dlt's dependency on semver
  allowed.
- The CLI, the platform and the MCP require filelock 4.3 or later, and the lock and both images
  carry 4.3.3, which fixes the advisories published against every earlier filelock, among them
  GHSA-j77v-qg7h-37qr and GHSA-hjx8-83j4-9x3q. The Airflow image had 3.32.6 from its upstream
  image; it now also installs virtualenv 21.16, the first that accepts filelock 4.
- The known limitations in `SECURITY.md` now say what they cover. Code in the Airflow and MCP
  containers on the setup VM reaches the master credentials of the Vecten-managed PostgreSQL
  instances on Azure as on AWS and Scaleway, and DAG code does so in an environment without
  `mcp`. Environments that share an AWS account are within reach of each other's deploy role. The Azure runbook no longer says
  the metadata firewall covers the Airflow and MCP containers: it covers extension services
  and the login gate.

## [0.2.0] - 2026-12-02

### Added

- Each release gets a GitHub Release page with its changelog section, the install command and
  the image references. Release candidates get none.
- The runtime packages run on Azure: secrets come from Key Vault, one vault per secret scope,
  and the dbt artifacts and the built commit go through an object store that speaks Azure
  Blob Storage as well as S3.
- `vecten bootstrap` prepares an Azure environment: its resource groups, state and backups
  storage accounts, one Key Vault per secret scope, a data-only blob writer role, and the
  `deploy` and `plan` managed identities, which GitHub Actions signs in as through federated
  credentials; GitHub gets variables only, no Azure secret.
- The Azure control plane plans and applies `terraform/azure` with the names bootstrap recorded,
  keeps the outputs in the state account, sets each Postgres server's admin password from its
  Key Vault secret after every apply, and lets `user add-admin` in over the opt-in public
  endpoint with the server's name verified. In CI it signs in with a fresh GitHub token for
  each Azure token, so a run longer than an hour keeps its access.
- The VM agent runs on Azure: it signs with the host's managed identity for Key Vault and Blob
  Storage, keeps service containers off the instance metadata service and Azure's host
  endpoint, sends Airflow's task logs to Blob Storage, and `apply.py dump` streams `pg_dump` of
  every database into a backups container for the final snapshot on destroy.
- `vecten ship` and `deploy` reach Azure hosts through managed Run Command, with the agent's
  whole output read from Blob Storage; a lease holds each host for one ship or dump at a time,
  through its health check and any rollback. `destroy` on Azure takes
  its final snapshot as a `pg_dump` of every database into the backups account, which outlives
  the environment, through a write-only link per dump, with each server's roles beside them;
  restore the roles with `psql`, then the databases with `pg_restore`.
- A Terraform root for Azure, `terraform/azure`: VMs with their own managed identities, Postgres
  Flexible Servers behind private endpoints with an opt-in public endpoint, a Blob container
  with per-host prefix rules, and DNS records in Azure DNS.
- Azure is a cloud choice for `vecten init`, `answer` and `next`: a project renders the thin
  `deploy/terraform/azure` root with Terraform's `azurerm` state backend, workflows that sign in
  to Azure with the job's OIDC token and hold no Azure secret, and an Azure section in
  `docs/runbook.md`, from what bootstrap creates to restoring a server from its final dump.
- `vecten guide cloud` and `guide domain` walk through an Azure subscription, the `az` login and
  an Azure DNS zone, and `vecten estimate` prices Azure from its list prices in
  `germanywestcentral`; each cloud's figures carry the date they were read.
- [Deploying to Azure](docs/deploy-azure.md): what an Azure environment is made of, the steps
  in order and the cost. The README and the docs name Azure wherever they list the clouds, and
  the release's live checks remove what an Azure bootstrap made.
- A ship whose job sets `VECTEN_IMAGE_REGISTRY` builds each host's project layer on the base
  images of that registry, as `vecten up` already does, so a stack can be shipped and tested on a
  real cloud before its images are published. The generated workflows do not set it; a
  pre-release check adds it to the ship job, and the hosts pull from that registry without
  signing in.

### Fixed

- `deploy`, `ship`, `promote` and `github push` exit 3 instead of 5 when a workflow watch
  ends without a confirmed outcome. The error identifies the run and how to resume watching.
- `vecten estimate` prices a `minimal` project with one component at the minimal VM, which every
  cloud's module deploys for it, rather than at that component's standard VM.
- Snowflake group binding allows five minutes for the grant check. Confirming a pending role
  checks it once, and the MCP server keeps answering other requests while the check runs.
- A sign-in the MCP gate began, finished after the server restarted without the gate, answers
  the usual "start again from your client" page instead of a server error.
- Extension installation preserves numeric-looking and date-like string identifiers. Quoting
  a string preserves spaces around the value.
- Non-finite numeric settings produce a configuration error. Missing Postgres schema helpers
  name the provisioner command to rerun.
- Connector recording help distinguishes the output limit from the 200-record upstream sample.
- An extension tool that asks the client for input keeps its request; definition notices wait
  for an ordinary result instead of being marked delivered and lost.
- The CLI starts with typer older than 0.26, which `pyproject.toml` allows; it failed on an
  import that only type checking needs.
- `vecten update` no longer depends on your own Git setup. With tag signing on it failed. With a
  global ignore matching a template file (such as `.env*`), global hooks or whitespace fixing,
  it could drop an upstream change or alter files without reporting a conflict. Template merges in
  `vecten update` and `vecten init --deploy` now require Git 2.32 or later.

## [0.1.2] - 2026-11-26

### Added

- Extension MCP tools can publish a title, description and annotations such as a read-only hint to clients ([#52](https://github.com/vecten/vecten-open/issues/52)).
- A connector can raise `vecten_platform.sync.TerminalConnectorError` to fail an object once and alert when retrying cannot help. Resources can use `unit_cursor` and `finish_unit` to commit paid work one unit at a time ([#131](https://github.com/vecten/vecten-open/issues/131)).
- Supply required extension settings during installation with repeatable `extension add --set key=value` options ([#134](https://github.com/vecten/vecten-open/issues/134)).
- Extensions can package skills for data users. Members of the configured groups can download them from the MCP apps page ([#55](https://github.com/vecten/vecten-open/issues/55)).
- Project CI checks formatting and validates each Terraform root before bootstrap ([#138](https://github.com/vecten/vecten-open/issues/138)).
- Both runtime images include third-party notices, the base image reference and an inventory of installed Debian packages ([#24](https://github.com/vecten/vecten-open/issues/24)).
- Project CI runs `vecten lock --check` to catch changed in-repo manifests, services, and apps ([#113](https://github.com/vecten/vecten-open/issues/113)).
- Projects and extensions can declare Airflow pools, variable defaults and viewer API accounts ([#42](https://github.com/vecten/vecten-open/issues/42)).
- Extension settings support nested object schemas, array, string and numeric constraints, and
  constant values ([#139](https://github.com/vecten/vecten-open/issues/139)).
- OAuth accepts HTTPS client metadata documents for public clients using authorization code and PKCE ([#41](https://github.com/vecten/vecten-open/issues/41)).
- Connector recording bounds extraction per object and supports redaction and a recording
  opt-out. Hand-written fixtures can be checked offline against declared objects
  ([#46](https://github.com/vecten/vecten-open/issues/46)).
- Connector authors can opt into `--record --record-inputs` to test parsing against saved
  upstream JSON in connector tests and local dbt builds. See [connector fixtures](docs/connectors.md#test-connector-parsing-offline).
  ([#6](https://github.com/vecten/vecten-open/issues/6))
- MCP extensions can update human memberships in their own groups after verified sign-in. Access health lists each managing extension.
- An area can opt into restricted staging and snapshot schemas. Existing area grants cover
  those layers once enabled and models are explicitly placed there
  ([#135](https://github.com/vecten/vecten-open/issues/135)). On Snowflake, opting in needs
  version 9 of the access procedures: rerun the provisioner script, and again whenever the
  opted-in areas change.
- The service login gate can verify the original host, URI and method supplied by a forward-auth proxy and redirect browsers to sign-in ([#101](https://github.com/vecten/vecten-open/issues/101)).
- Deployment plans name the bound service volumes that will be lost when an AWS or Scaleway
  host is removed or replaced. The apply workflow also prints the warning before applying
  ([#129](https://github.com/vecten/vecten-open/issues/129)).
- Deployed Airflow can sign administrators in with the MCP’s OpenID Connect provider and shared administrator list ([#5](https://github.com/vecten/vecten-open/issues/5)).
- `vecten up` reports each active component’s base image and how to select published images when a local build was chosen ([#21](https://github.com/vecten/vecten-open/issues/21)).
- The Analytics screen checks each bound container app’s HTTP health when opened ([#115](https://github.com/vecten/vecten-open/issues/115)).

### Changed

- The four packages are now marked beta (`Development Status :: 4 - Beta`), and the READMEs say so.

### Fixed

- A recorded binary column replays as the same bytes. Fixtures write it as `0x` hex, which
  the recorded column type turns back into bytes; before, replay kept the text in a variant
  column and left the column empty.
- `vecten dbt-build-local` accepts a connector whose only fixture is an input sample that kept
  no rows, and replay checks that sample.
- NGINX starts when a hostname is longer than 46 characters, as Scaleway hostnames under a
  multi-level domain often are. It refused to start, so the ship's health check timed out.
- The first deploy of a project whose platform builds a Snowflake warehouse no longer fails
  to sign in to Snowflake before the environment's warehouse exists.
- MCP browser pages show the Vecten mark in browser tabs. On service hosts, the sign-out
  page can load its icon, stylesheet and fonts after the session ends
  ([#187](https://github.com/vecten/vecten-open/issues/187)).
- MCP and Airflow OIDC sign-in support Microsoft Entra ID's `xms_edov` claim for a single
  workforce tenant. Set it in `vecten.toml` or with `vecten answer` ([#190](https://github.com/vecten/vecten-open/issues/190)).
- An area revoke attempts every previously granted schema and reports any that still need
  a retry. Snowflake access procedures version 7 track partial schema grants and check the
  role's remaining visible privileges when a revoke fails. The revoke stays pending even
  after a drop because Snowflake can restore grants with `UNDROP`. An ACCOUNTADMIN installs the
  update with `vecten mcp provisioner-script` and confirms it with `--confirm-run`
  ([#116](https://github.com/vecten/vecten-open/issues/116), [#117](https://github.com/vecten/vecten-open/issues/117)).
  Every Snowflake project with the MCP reruns the script once after upgrading; `vecten next`
  lists it.
- Group bindings in shared Snowflake accounts check inherited grants before binding or
  confirming a role. Access health reports bindings that later reach another environment or
  cannot be verified. A shared account installs the check with version 8 of the access
  procedures, which the same provisioner script rerun provides.
- `vecten up` starts Airflow locally for Snowflake projects configured with both platform
  and MCP components. The generated NGINX service depends only on the local Airflow API
  ([#133](https://github.com/vecten/vecten-open/issues/133)).
- `vecten init` keeps a Snowflake platform project’s recorded shared-account choice in
  `vecten.toml` and renders the corresponding runbook through subsequent updates
  ([#132](https://github.com/vecten/vecten-open/issues/132)).
- The shared-account Snowflake teardown instructions drop the environment’s MCP sign-in policy
  before the security integration it references ([#122](https://github.com/vecten/vecten-open/issues/122)).
- `vecten connector run <source> --record` saves each object's dlt schema beside its fixture.
  The connector test and `vecten dbt-build-local` preserve JSON columns, nesting and merge keys
  on replay. Existing JSON Lines fixtures still load with dlt's default inference.
  ([#45](https://github.com/vecten/vecten-open/issues/45))
- The first guided project now initializes in the folder where Claude Code started, even
  when it contains `.claude/` or Finder's `.DS_Store`. If other entries block initialization,
  the CLI lists them. The guide explains the project name format and checks it when you answer.
- The guide checks for the CLI before intake and installs a missing copy with uv and Python 3.14 ([#20](https://github.com/vecten/vecten-open/issues/20)).
- Airflow syncs and dbt builds use the release's locked Snowflake connector. Syncs now skip
  dlt's Airflow Variable lookups by default. Set `PROVIDERS__ENABLE_AIRFLOW_SECRETS=true`
  to read dlt configuration from Airflow Variables
  ([#136](https://github.com/vecten/vecten-open/issues/136), [#137](https://github.com/vecten/vecten-open/issues/137)).
- Generated semantic field names use lowercase while their SQL expressions preserve the physical
  column. With metrics present, platform project validation applies MetricFlow’s default
  semantic-manifest rules to the generated datasets and metrics ([#142](https://github.com/vecten/vecten-open/issues/142)).
- A shared-account Snowflake environment parses project datasets under its own database in
  `vecten dbt --env` ([#142](https://github.com/vecten/vecten-open/issues/142)).
- Deploy checks existing Snowflake object names in the saved Terraform plan before applying
  either root. A failed first dispatch leaves the layout open for correction
  ([#99](https://github.com/vecten/vecten-open/issues/99)).
- After confirming an identity or changing MCP onboarding answers, `vecten promote --status` verifies the target environment’s last successful ship in a fresh checkout. `vecten next` uses the saved result offline before offering user administration ([#100](https://github.com/vecten/vecten-open/issues/100)).

### Security

- Service login checks run in an isolated gate container and existing sessions remain usable while the MCP process restarts ([#102](https://github.com/vecten/vecten-open/issues/102)). Existing deployments with a bound login route need a one-time permissions update before the first upgraded ship. On Scaleway, run `vecten bootstrap --env <env>` first. On both clouds, pause `ship.yml`, push with `vecten github push --no-wait`, run `vecten deploy --env <env>`, then re-enable the workflow. Deploy applies the permissions and ships the commit. Environments without a bound login route upgrade normally.
- Each running extension service and container app gets a Docker network shared only with
  NGINX. NGINX clears incoming `X-Vecten-On-Behalf-Of` headers so only the app can set
  viewer attribution on its outbound MCP calls.
  ([#90](https://github.com/vecten/vecten-open/issues/90), [#118](https://github.com/vecten/vecten-open/issues/118))
- The local Airflow stack reads its admin password file from tmpfs and removes the old on-disk copy during `up` or `down` ([#33](https://github.com/vecten/vecten-open/issues/33)).
- The CLI requires filelock 4.2.1 or later and the lock pins 4.2.12, which fix the lock-file advisories reported against 3.32.7, among them GHSA-69hj-f68j-2879 for `UnixFileLock`, the lock behind the CLI's token cache.

## [0.1.1] - 2026-11-18

### Added

- Analytics apps ([#39](https://github.com/vecten/vecten-open/issues/39)): an extension declares
  a dashboard in the `vecten.apps` group and a project binds it to MCP groups in
  `[apps.<extension>.<app>]`. A `container` app (Streamlit through `runtime = "streamlit"`, or
  any command and port) runs as a service on its own hostname. It reads data through the MCP as
  its app principal `svc_app_<app>`, with the roles of the groups the app admits only, held to
  its declared datasets in `describe`, `search`, `query_metrics` and `sql-exec`, which accepts
  only those datasets' tables and a list of reporting functions per warehouse. A bound group
  that cannot read every declared dataset admits no one and is reported in access health and
  `vecten issues`; the viewer passed in `X-Vecten-On-Behalf-Of` is recorded in the audit.
  `vecten app connect <extension>.<app> --env <env>` creates or rotates the principal and stores
  its credentials where the app's host reads them; `--groups-only` follows a binding change
  without rotating. The admin panel's Analytics screen, `GET /api/admin/apps`, the `list_apps`
  tool and the `/apps` page list the apps. Every viewer of one app sees the same data. The gate
  in front of an app's hostname lets in only people in a group the app admits. Publishing a
  `snowflake` app comes later; a laptop app reads no data. See
  [analytics apps](docs/analytics-apps.md).
- Extensions from a git repository: `vecten extension add '<name> @ git+https://<host>/<repo>@<tag
  or commit>[#subdirectory=<dir>]'` records the extension at a full commit, with prefixed tags
  such as `acme-resolution/v1.2.0` for a repository holding several, and a `source_sha256` of its
  files. The git credential lives only in `.env` (`GIT_CREDENTIALS`) and in CI (the
  `VECTEN_GIT_CREDENTIALS` secret or a GitHub App token minted per job, handed only to the step
  that runs `vecten`); `vecten ship` fetches the recorded commit in CI, checks its hash and
  ships the source in the bundle, and each host checks the hash again and builds it like an
  in-repo extension. `vecten extension sync` installs the committed CLI lock on another laptop
  or in CI. A laptop's ship or deploy refuses to dispatch when CI holds no credential for a
  private source ([#35](https://github.com/vecten/vecten-open/issues/35)).
- Several environments of a Snowflake project in one account: `shared_account = true` under
  `[warehouse]` gives each environment its own database `<BASE>_<ENV>`, warehouse, roles,
  loader, provisioner, External OAuth integration and users, every account-level name ending
  in `_<BASE>_<ENV>`. `next` asks it after the Snowflake account, `vecten answer
  snowflake_shared_account yes|no` records it and `init --deploy` writes it
  ([#34](https://github.com/vecten/vecten-open/issues/34)).
- Each environment records the Snowflake layout and base of its first deploy and keeps them;
  `deploy` refuses a changed layout or base, a hyphen in a shared environment's name and a
  suffix over 64 characters ([#34](https://github.com/vecten/vecten-open/issues/34)).
- In a shared account the MCP's users are bound to their environment's integration by an
  authentication policy, the provisioner and loader sign in by key pair only, and the
  administrator's script runs as one block that stops at a name another project or environment
  holds ([#34](https://github.com/vecten/vecten-open/issues/34)).
- `osi/` sources naming the project's database are read as the environment's, so one commit
  serves every environment of a shared account
  ([#34](https://github.com/vecten/vecten-open/issues/34)).
- `destroy --delete-data` in a shared account refuses while the provisioner's users and roles,
  its user or the integration stay, printing the statements that drop them; several guarantees
  of shared accounts await live checks on a Snowflake account
  ([#34](https://github.com/vecten/vecten-open/issues/34)).
- Each environment of a Snowflake project names its own account in its tfvars; `[warehouse]
  account` names `prod`'s, and `ship` hands the environment's account to its hosts
  (`VECTEN_SNOWFLAKE_ACCOUNT`). With fixed names an account still holds one environment
  ([#34](https://github.com/vecten/vecten-open/issues/34)).
- In-repo extensions: an extension package kept in the project under `extensions/<name>/`,
  registered with `vecten extension add ./extensions/<name>`, locked with its third-party
  dependencies only, installed editable in the CLI's environment and built from the bundle on
  every host. `vecten extension new <name> [--template <dir or git+https://…@<ref>>]` creates
  one from a template or the built-in skeleton, once.
- `vecten lock` writes `requirements.txt` (one pin per extension), one lock per component and
  `extensions.lock.json` together. An extension's `platform`, `mcp` and `cli` extras install
  only in that component, and `[dependencies.platform|mcp|cli] python` in `vecten.toml` adds a
  project's own packages to one component. Each lock records a hash of its inputs, which `up`
  and the bundle build check, naming `vecten lock` when stale; re-locking keeps existing pins,
  and `--upgrade <package>` moves one. `extension add` locks the same way, and `connector add`
  re-locks a project that already has locks ([#50](https://github.com/vecten/vecten-open/issues/50)).
- `[dependencies.platform] system` and `[dependencies.mcp] system` in `vecten.toml` install
  Debian packages into that image's project layer, as root before the Python packages, leaving
  no apt lists and returning to the image's user. Entries are validated as package names
  ([#50](https://github.com/vecten/vecten-open/issues/50)).
- Any extension can declare the secrets it reads and a schema for its settings in a
  `vecten.manifest` entry point; a project declares its own in `vecten.toml` (`secrets`,
  `[settings.project]`). A secret's prefix decides where it is delivered (`MCP_` names to the
  MCP server, others to Airflow), the same way on the laptop and on every VM. Settings live in
  `[settings.<extension>]` with `env.<env>` overrides, are checked against the schema by
  `vecten lock`, `up`, `ship` and the MCP server's startup, and are read, with declared secrets,
  through `vecten_shared.context` ([#49](https://github.com/vecten/vecten-open/issues/49)).
- Extension services: an extension declares a long-running process and its HTTP routes in a
  `vecten.services` entry point, `vecten lock` records it in `extensions.lock.json`, and the
  project binds it in `[services.<extension>.<service>]` of `vecten.toml` (hostname, host,
  limits, and each route's `public` or `login` access, `groups` and `allow`); `extension add`
  writes the binding from the extension's suggestions and names every public route. A bound
  service runs from its host component's project image on the deployed host and under
  `vecten up` (at `https://<label>.localhost:8443`, unless `local = false`), on its own Docker
  network that only NGINX joins, with memory and CPU limits, an optional host-local volume, no
  cloud credentials (the VM agent blocks the metadata address, at boot too, through
  `vecten-services-guard.service`) and only the secrets its extension declares. Each routed
  service gets its own hostname: `vecten deploy` creates the DNS record on AWS and Scaleway, the
  next ship its certificate, and NGINX serves only the bound paths, clearing the `X-Vecten-*`
  identity headers clients send. `login` routes sign people in through the MCP's gate and pass
  the service who they are in those headers. `ship` reports each service's health, the routes
  waiting for a deploy and the volumes of services a host no longer runs, and never rolls back
  for a service; `next` notes unbound services and offers the deploy a new hostname needs. A
  project without services renders and deploys exactly as before; one that binds a hostname
  runs `vecten update` first. See [extension services](docs/services.md)
  ([#38](https://github.com/vecten/vecten-open/issues/38)).
- Deployed hosts: `dags_paused_at_creation = true` in `deploy/envs/<env>.tfvars` makes that
  environment's new DAGs start paused, `[airflow] allow` in `vecten.toml` limits which networks
  reach `airflow.<domain>` (Airflow's health path stays open for `vecten ship`), and
  `root_volume_size_gb` in the tfvars sizes every VM's root volume on AWS and Scaleway. Every
  default is the current behaviour.
- `build_sync_dag` takes `stages` (objects that run in a declared order, each stage once the
  one before it synced), `params` (run parameters passed to the connector's `source()`),
  `pool`, `guard` (a function whose falsy return skips the run without failing it),
  `timezone` (the zone a cron schedule is read in) and `paused_at_creation`. A DAG file that
  passes none of them behaves as before.
- An extension connector's declaration takes `groups`: each group's objects, cron `schedule`
  and `timezone`. `connector add` renders one sync DAG per group on its own schedule; an
  extension that declares no groups still gets the one `default` group on `@daily`.
- `dbt_build` has run parameters `select`, `exclude` and `full_refresh` for a manual run, and
  `build_dbt_dag` takes their defaults, `trigger="any"` (build when any awaited group updated
  rather than all of them) and `paused_at_creation`; `dbt_assets(config, groups)` narrows the
  awaited groups. A green build emits the `dbt_build` asset (`vecten://dbt/build`). A
  narrowed build skips `mark_built`, so the built commit still means the whole bundle built.
- A project lists its own dbt packages in `dbt/project-packages.yml`: dbt hub packages pinned
  to one release and public git repositories pinned to a full commit id. `vecten dbt`,
  `vecten dbt-build-local` and the dbt DAG's `deps` task append them to the generated
  `dbt/packages.yml`, and the file ships in the bundle. An unpinned, private, local or tarball
  entry, a duplicate, or one named like a generated entry exits 6 before dbt runs. A deployed
  host needs outbound HTTPS to `hub.getdbt.com` and GitHub, which both clouds' hosts already
  have.
- `vecten dbt --env <env> <args>` runs dbt against a deployed environment's Snowflake warehouse
  as its `LOADER` user, with the key from that environment's secrets store passed to dbt
  through its process environment only. On `prod` only commands that build nothing run
  (`compile`, `test`, `ls`, `show`, `debug`, `parse`, `source freshness`, `docs generate`,
  `deps`, `clean`, `docs serve`). `test` leaves out unit tests and refuses `--store-failures`,
  and `test` and `source freshness` are refused while the project declares on-run hooks or a
  test stores its failures. Every command runs on other environments. A Postgres project is
  refused, because its deployed warehouse is on a private network.
- Restricted areas, in the schema convention's version 2, a superset of version 1:
  `[areas.<area>]` in `vecten.toml`, with an optional `access.groups` list, declares the
  schemas `core_<area>` and `marts_<area>`, which no warehouse role reads until an admin grants
  the area to a group. Their models follow the core and marts rules, each mart in
  `marts_<area>` becomes a dataset whose source names that schema, and
  `convention_model_naming` fails a model in a `core_<name>` or `marts_<name>` schema whose
  area is not declared. `vecten dbt-build-local`, the dbt DAG and `vecten dbt` (with or
  without `--env`) pass the declared areas to dbt as the var `vecten_areas`, merged into a
  `--vars` given by hand. `vecten update` moves an existing project's
  `docs/schema-convention.md` and `convention_version` to version 2
  ([#51](https://github.com/vecten/vecten-open/issues/51)).
- Area grants: `vecten grant --area <area> --group <group>`, the admin panel and the admin API's
  `grant` with kind `area` grant a group both of an area's schemas, applied and revoked
  together, each with its own future or default grant, so a mart dbt rebuilds there is readable
  by the granted groups and no one else before any reconciliation. A grant of an area with no
  `[areas.<area>]` entry is refused naming it. Schema grants accept a declared area's schemas,
  and reconciliation's drift pass covers them. `next` asks for an area's `access.groups`
  (answered with `vecten answer access.<area>`) and, after deploy, reports the command that
  grants each declared group the area. Snowflake's `READ_GRANT` and the Postgres helpers accept
  schemas matching `(core|marts)_<area>` by pattern; on Postgres the setup `ship` runs creates
  every declared area's schemas as `loader` before it installs the helpers. An area removed
  from `vecten.toml` has its grants revoked and forgotten. The access procedures are version
  5: until an ACCOUNTADMIN reruns `vecten mcp provisioner-script`, grants that reach an area
  are refused and drift is neither listed nor revoked, while every other grant keeps
  reconciling ([#51](https://github.com/vecten/vecten-open/issues/51)).
- Relations no model builds are reported. dbt does not drop a relation it stops building, so
  a mart moved into an area leaves its old copy in `marts`, readable by every group that reads
  `marts`. After a green build that leaves no node out, the dbt DAG writes the relations its
  models, snapshots and seeds build to `platform/dbt/built_relations.json`, and each
  reconciliation lists in access health every relation in `core`, `marts` and the declared
  areas' schemas that the record does not name, with its kind and the `DROP` statement for it;
  `vecten issues` shows each as an `ask` issue. The MCP drops nothing. It lists none before
  such a build, or after a narrowed or red build until the next full one. On Snowflake the
  list comes from `READ_GRANTS` called with no target, and the access procedures are version
  6: until an ACCOUNTADMIN reruns `vecten mcp provisioner-script --env <env>` the listing waits,
  while area grants and drift keep working with version 5, and `vecten next` and
  `vecten issues` name the rerun. `vecten deploy` gives the MCP host read access to the new
  record on AWS and Scaleway ([#51](https://github.com/vecten/vecten-open/issues/51)).
- Read grants on Snowflake cover every relation kind a mart can be: a schema or area grant
  grants and revokes `SELECT` on all and future tables, views, materialized views, dynamic
  tables, external tables and Iceberg tables, and a dataset grant names its relation's kind,
  read back through `SHOW GRANTS`. On a grant, a kind the account refuses is a failure in
  access health carrying Snowflake's message, the other kinds still apply, and
  `vecten grant` exits with code 5 naming the refusals; a refusal on tables or views fails the
  grant. A revoke the warehouse refuses while the role still reads in the schema fails and
  stays recorded, so every reconciliation retries it
  ([#51](https://github.com/vecten/vecten-open/issues/51)).
- A group's warehouse role can be named at creation (`vecten group add finance --role
  fin_readers`, or the panel), and a group named like an existing role is refused naming
  `--role` and `vecten group bind`. A group can bind a role the client already has:
  `vecten group bind <group> <role>` prints the review statement and the grant nesting it
  under the group's role for an administrator to run, `--confirm` records it once the grant is
  in place, and `vecten group unbind` forgets it and prints the revoke. The server never
  grants, alters or drops a bound role; Postgres refuses a role reaching a superuser-like
  attribute, a predefined `pg_` role or a managed role, and Snowflake prints a recursive
  review of the role's grants. Access health and `vecten issues` report a confirmed binding
  whose grant is gone and any other role nested under a group's role. While a role is bound,
  the startup check refuses `USAGE` on a group role held by `PROVISIONER`. Policies on a bound
  role use `IS_ROLE_IN_SESSION` (Snowflake) or `pg_has_role` (Postgres), not
  `CURRENT_ROLE()` ([#51](https://github.com/vecten/vecten-open/issues/51)).
- Promotion between environments ([#37](https://github.com/vecten/vecten-open/issues/37)).
  `[deploy] promotion = ["dev", "prod"]` in `vecten.toml`, recorded with
  `vecten answer deploy.promotion dev,prod` and removed with `none`, makes a merge ship the
  first environment only; each later one ships only through
  `vecten promote --env <env> [--commit <sha>]`, which ships a commit the environment before it
  shipped, the one it shipped last by default. `--commit` with an older commit rolls an
  environment back, and `vecten promote --status` lists what each environment shipped last.
  Every ship in GitHub Actions sets the commit status `vecten/ship/<env>` (`pending`, then
  `success` or `failure`), and CI refuses, before any host or Terraform changes, a commit off
  the default branch or one the environment before did not ship. A promoted run takes its
  bundle, tfvars, Terraform roots and `vecten` version from the promoted commit and the
  environment's facts from the default branch. `vecten deploy --env <later env>` applies and
  ships the same promoted commit. `vecten next` walks the environments in order, the deploy
  gate of a later one saying it ships what the one before it shipped, and renews keys for every
  environment; `vecten github push` names the promotion after the first environment's ship;
  the `operate` skill reads issues per environment and asks before it promotes a fix. The CLI
  refuses an order while the project's workflows predate it, naming `vecten update`. Without
  an order a merge ships `prod`, as before.

### Changed

- `requirements.txt` holds only extension pins after the first `vecten lock`; connector
  dependencies live in the locks. Locks written by an earlier release keep building until then.
- The `connector` skill names the `build_sync_dag` option for each scheduling request, and says
  that a new sync DAG syncs the latest whole day as soon as it is unpaused rather than at the
  next midnight.
- `vecten dbt` on a Snowflake project without `--env` now names `--env` alongside
  `vecten dbt-build-local` in its refusal.
- With the `mcp` component, the MCP's state is the only owner of the default group's reads
  on `core` and `marts`: the Snowflake module, the provisioner script and the Postgres setup
  SQL no longer grant `analyst` anything on a schema, and the MCP's first reconciliation
  applies the grants it seeded. A revoke of `marts` from the default group now survives
  `deploy`, `ship` and a rerun of the provisioner script
  ([#51](https://github.com/vecten/vecten-open/issues/51)). Without the `mcp` component the
  deploy grants them as before.
- On HTTPS every browser cookie the MCP sets on `mcp.<domain>` (the sign-in, the browser
  session, the connected-clients and set-password forms, and the admin panel's and `/apps`
  page's sessions) carries the `__Host-` prefix, so no other hostname under the domain, such as
  an extension service's, can set one. The MCP no longer reads the cookies an earlier release
  set: everyone signs in again once after the upgrade, in the browser. MCP clients keep their
  tokens. See [browser cookies](docs/mcp-identity.md#browser-cookies).
- Reconciliation converges in both directions: it reads the read grants (`USAGE` on a schema,
  current and future `SELECT`) that `analyst` and every group role hold in the convention and
  `raw_` schemas, and revokes those the state does not hold. Access health lists every grant
  added, revoked or found drifting, and the database-level future grants of those roles;
  `vecten issues` reports drift that was kept and an outdated install of the access
  procedures. The setting `reconcile_drift` (`revoke` or `report`) is in the admin panel's
  settings: a new deployment starts with `revoke`, and a deployment whose MCP state an earlier
  release created starts with `report`.

  **Upgrading.** Snowflake deployments with the MCP: `vecten deploy` forgets the old
  `analyst_schema` and `analyst_future` resources without revoking them (the plan destroys
  nothing); then an ACCOUNTADMIN reruns `vecten mcp provisioner-script --env <env>` and the
  run is confirmed with `--confirm-run`, which installs `VECTEN_ACCESS.READ_GRANTS` and the new
  `READ_GRANT`. Until then the MCP keeps applying grants but reads no drift, and
  `vecten issues` and `vecten next` name the step: the confirmation records the procedures'
  version under `[environments.<env>] access_version`, and a run confirmed by an earlier
  release, which recorded none, counts as older. Postgres deployments need nothing beyond the
  next ship, and an existing Postgres warehouse needs no rerun; there the drift report starts
  at once.

  **Before upgrading**, remove every dbt `grants:` config and granting post-hook from the
  dbt project, and override any a dbt package sets with `+grants: {}` under the package's name
  in `dbt/dbt_project.yml`: from this release every dbt run, local or on a host, stops before
  it builds anything while one remains.

  **Adding the MCP.** A deployment that ran without the `mcp` component and adds it, and an
  MCP-only project over a warehouse that already has an `ANALYST` role (`analyst` on Postgres),
  get a new MCP state, which starts in `revoke` mode. Its first reconciliation runs as the MCP
  starts and revokes, with no report first, every read grant in scope that a managed role holds
  and the state does not, such as grants made by hand on `staging`, `snapshots` or a `raw_`
  schema. List the role's grants before the MCP's first start; the
  [MCP identity guide](docs/mcp-identity.md) gives the statements
  ([#95](https://github.com/vecten/vecten-open/issues/95)).

  After the upgrade of a deployment that already ran the MCP nothing is revoked: the
  deployment is in `report` mode. Read the drift in
  access health or `vecten issues`, record every grant you want to keep with `vecten grant`
  (a schema grant, or a dataset grant for a relation the semantic model has as a dataset),
  then set `reconcile_drift` to `revoke`. A grant that cannot be recorded is revoked from then
  on: `SELECT` on a relation that is not a dataset, a grant on a single relation of `staging`,
  `snapshots` or a `raw_` schema that is not a dataset. A post-hook that grants is revoked on
  every pass and granted again by every build, so it must be gone before the switch.
  Grants in other schemas or databases, and grants to roles the MCP does not manage, are never
  touched.

  **Rolling back.** After the provisioner script was rerun, an earlier release's MCP refuses to
  start beside `USAGE` on the new procedure. Before starting it, an ACCOUNTADMIN runs
  `REVOKE USAGE ON PROCEDURE <DATABASE>.VECTEN_ACCESS.READ_GRANTS(VARCHAR) FROM ROLE
  PROVISIONER;` (or drops the procedure). The earlier release's grants come back with it:
  its Terraform resources grant `ANALYST` `USAGE` and future `SELECT` on `CORE` and `MARTS`
  again.
- Rebuilt relations keep their grants. A Snowflake project's `dbt/dbt_project.yml` sets
  `+copy_grants: true` for every model, so a table or view dbt replaces keeps the grants of
  the one it replaces, dataset grants included, in the same statement; `vecten update` adds the
  setting to an existing project and leaves the rest of the file as it is. A new convention
  test, `convention_no_grants`, fails the build when a model, snapshot or seed sets dbt's
  `grants` config, or a Snowflake model sets `copy_grants` to `false`; it runs at the start of
  every dbt run (an `on-run-start` hook of the convention package), so the run stops before
  dbt builds or grants anything, and it covers dbt packages' models too, naming the package
  and the `+grants: {}` override for `dbt/dbt_project.yml`. On Postgres, which
  cannot copy grants, the dbt DAG records when each build finished
  (`dbt/build_finished_at`, beside the built commit) and the MCP reconciles as soon as that
  time changes, so a dataset grant a rebuild dropped returns within a minute.
- The rendered `ship.yml`, `deploy-platform.yml` and `terraform-apply.yml` read the promotion
  order when they run: the push gate is `vecten ship --check` without `--env`, the apply and
  ship workflows take a `commit` input (the run's own commit by default) and grant
  `statuses: write`, and each job installs the `vecten` version the commit's `scaffold_version`
  names. `vecten update` brings them to existing projects; without an order they ship `prod` on
  every push as before, and also set `vecten/ship/prod`.
- `vecten ship --env <env>` from the laptop refuses an environment after the first of the
  promotion order, naming `vecten promote`, and `vecten github push` waits for the ship only
  once the order's first environment (`prod` without an order) is deployed.

### Fixed

- `next` reports a deployed environment's items (the MCP's identity, the provisioner-script
  rerun, users, access grants, the connection) after the local loop's items while those are
  outstanding, where it reported none of them before the local loop was clear. An environment
  not yet deployed still waits for the local loop.

- `--env <env>` commands that reach or name the MCP (`vecten login`, `user`, `group`, `grant`,
  `issues`, `mcp admin-link`, `mcp connection`, `mcp provisioner-script` and the sign-in items
  of `next`) use the environment's own domain from `deploy/envs/<env>.tfvars`, not prod's
  `[deploy] domain` ([#36](https://github.com/vecten/vecten-open/issues/36)).
- A sync DAG no longer publishes its asset when an object failed, so `dbt_build` no longer
  builds on a partial sync. The asset now follows the `check` task, and existing DAG files
  pick this up unchanged.
- Drift on future `SELECT` grants is one `vecten issues` entry per object kind: a role holding
  future `SELECT` on tables and on views in one schema gets two issues, titled as in
  `FUTURE SELECT on views in marts`, where both shared one id before. The id ends in the kind
  (`iss_mcp_drift_analyst_FUTURE-SELECT_marts_table`), and `issues show` lists it as
  `object`. The MCP's log and revoke failures name the kind the same way.
- `vecten dbt-build-local` builds a Snowflake project whose models set `snowflake_warehouse` or
  are materialized as `dynamic_table`. The emulation has one warehouse, so no model switches
  warehouse, and it builds a dynamic table as a table of the same name; `osi/datasets.json`
  names it as on Snowflake. The build on Snowflake is unchanged.
- The Snowflake script of `vecten mcp provisioner-script` selects the environment's warehouse
  first, so an ACCOUNTADMIN whose session has no default warehouse runs it to the end; its
  checks stopped with error 000606 before. Its last query prints the `DROP` for each user and
  role the provisioner owns under the column `drop only after a destroy without a state
  restore`: on a running environment they are the MCP's group roles and users, to keep.
- `vecten deploy` runs the Snowflake root's Terraform on the environment's warehouse, so the
  first deploy of an environment in a shared account completes when the deploy user has no
  default warehouse. It stopped with error 000606 reading back the loader's sign-in policy,
  after setting it on the user.
- A service's `login` routes and an analytics app on a host without the MCP admit people: NGINX
  verifies the MCP's certificate through the cross-signed certificates Let's Encrypt's chains
  reach the bundled roots by. It checked one level, refused the chain and answered 500.
- An analytics app admits a group through a restricted-area grant (`vecten grant --area`), on
  the area's schemas the warehouse granted in full. Only dataset and schema grants counted, so
  an app over an area admitted none of the area's groups.

## [0.1.0] - 2026-11-09

The first public release.

- The `vecten` CLI over two components: `platform` (dlt ingestion, Apache Airflow
  orchestration, dbt modelling to schema convention 1, an Apache Ossie semantic model) and
  `mcp` (the Model Context Protocol server over the warehouse, with one warehouse identity per
  person, an audit with receipts, usage analytics and the feedback loop).
- Deploys to AWS and Scaleway with Postgres or Snowflake, through GitHub Actions and
  Terraform; runs on a laptop with Docker.
- Five agent skills (`guide`, `connector`, `model`, `semantic`, `operate`), shipped in the
  package, vendored into every project and published as a Claude Code plugin, with their
  evaluations.
- Published as `vecten`, `vecten-platform`, `vecten-mcp` and `vecten-shared` on PyPI and as
  `ghcr.io/vecten/vecten-airflow` and `ghcr.io/vecten/vecten-mcp`.

[Unreleased]: https://github.com/vecten/vecten-open/compare/v0.2.1...HEAD
[0.2.1]: https://github.com/vecten/vecten-open/compare/v0.2.0...v0.2.1
[0.2.0]: https://github.com/vecten/vecten-open/compare/v0.1.2...v0.2.0
[0.1.2]: https://github.com/vecten/vecten-open/compare/v0.1.1...v0.1.2
[0.1.1]: https://github.com/vecten/vecten-open/compare/v0.1.0...v0.1.1
[0.1.0]: https://github.com/vecten/vecten-open/releases/tag/v0.1.0
