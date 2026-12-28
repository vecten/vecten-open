# shared/deploy Specification

## Purpose
Projects can deploy their ingestion and modelling runtime (`platform`), their warehouse server (`mcp`), or both on AWS, Scaleway or Azure. This specification covers the provider interface, bootstrap, cloud services, Snowflake module, environment layout and CI workflows.

## Requirements

### Requirement: Components and profile

An environment SHALL carry the components named by `components` in `vecten.toml`: `platform`, `mcp` or both. `profile` in `vecten.toml` SHALL be `standard`, the default, or `minimal`. Under `standard` each component runs on its own VM and the state databases on their own instance; under `minimal` one VM and one instance carry everything. The hostnames `airflow.<domain>` and `mcp.<domain>` SHALL be issued under every profile, and each service hostname `vecten.toml` binds SHALL resolve to the VM that runs the service's `host` component.

#### Scenario: Both components, standard

- **WHEN** `deploy --env prod` runs for a project with both components and the default profile
- **THEN** two VMs exist, one running the `platform` profile and one running the `mcp` profile, and two Postgres instances exist
- **AND** `airflow.<domain>` resolves to the first VM and `mcp.<domain>` to the second

#### Scenario: Both components, minimal

- **WHEN** `deploy --env prod` runs with `profile = "minimal"`
- **THEN** one VM runs both Compose profiles and one Postgres instance holds every database
- **AND** both hostnames resolve to it

#### Scenario: MCP only

- **WHEN** `deploy --env prod` runs for a project whose `components` is `["mcp"]`
- **THEN** one VM runs the `mcp` profile and no Airflow service exists
- **AND** `mcp.<domain>` resolves to it

#### Scenario: Service hostname under standard

- **WHEN** `deploy --env prod` runs for a project with both components that binds `portal` to a service on `mcp`
- **THEN** `portal.<domain>` resolves to the MCP VM

### Requirement: Supported clouds

A cloud outside `aws`, `scaleway` and `azure` SHALL be refused by name before any Terraform runs.

#### Scenario: Unsupported cloud

- **WHEN** `vecten.toml` names a cloud outside the three
- **THEN** the deploy exits with an error listing the supported clouds before any Terraform runs

### Requirement: Provider interface

Every provider SHALL offer the same eight operations: `bootstrap` an environment for CI, `provision` an environment and return its outputs, `destroy` it, `put_secret`, `get_secret`, `connection(env, db)` for `db` one of `warehouse`, `airflow` and `mcp_state`, `log_target` for an environment, and `ship(env, component, project_dir)` to place the content bundle on the component's host and start its profile. Providers SHALL exist for `aws`, `scaleway`, `azure` and `local`.

#### Scenario: Contract across providers

- **WHEN** the provider contract tests run
- **THEN** all four providers pass the same test set with their cloud SDKs mocked

#### Scenario: Connection per database

- **WHEN** `connection` is asked for `airflow` and for `mcp_state` in the same environment
- **THEN** both point at the environment's `state` instance
- **AND** each names its own database and its own role

### Requirement: connection returns a typed specification

`connection` SHALL return a typed specification, kind, host, database, role or user, authentication method and, for Snowflake, account, role and warehouse, never a string.

#### Scenario: Snowflake connection

- **WHEN** `connection` is asked for `warehouse` on a Snowflake project
- **THEN** the specification carries the account, the role and the warehouse, and names External OAuth as the authentication method

#### Scenario: Unknown database name

- **WHEN** `connection` is asked for a `db` outside the three
- **THEN** the call fails naming the three allowed values

### Requirement: Local provider

The `local` provider SHALL read secrets from `.env`, SHALL return the local stack's Postgres for every `connection` database, SHALL name a local Docker volume as the log target, SHALL do nothing on `bootstrap` or `provision`, and SHALL treat `ship` as a no-op for every component.

#### Scenario: Secret on the laptop

- **WHEN** a DAG asks the provider for a secret while running under `up`
- **THEN** the value comes from `.env`

#### Scenario: Provision locally

- **WHEN** `provision` is called on the local provider
- **THEN** it returns without creating anything and without error

### Requirement: Runtime code uses only get_secret, connection and log_target

Code that runs inside DAGs, connectors and the MCP server SHALL use only the provider's `get_secret`, `connection` and `log_target` operations, with one exception: the MCP server SHALL call `put_secret` for `mcp/impersonator`, because it rotates that credential. `bootstrap`, `provision`, `destroy` and `ship`, and `put_secret` for any other name, SHALL be reachable only from the CLI.

#### Scenario: Runtime inspection

- **WHEN** rendered DAGs, connectors and the server image are inspected
- **THEN** none call `bootstrap`, `provision`, `destroy` or `ship`
- **AND** only the server image calls `put_secret`, and only for `mcp/impersonator`

### Requirement: Ship reaches the VM without SSH open to the internet

`ship(env, component, project_dir)` SHALL place the content bundle on the component's VM, build the project image layer there, run the in-database setup script when the component owns a database, and start that component's profile, without opening SSH to the internet: AWS through SSM Run Command; Azure through a managed Run Command on the VM; Scaleway, which offers no run-command API, by a pull. On Azure the bundle SHALL be uploaded under `bundles/<host>/` in the environment's container, the command SHALL fetch it and run the same VM agent as on AWS, and the command's output and error SHALL be written as blobs by the host's identity under the host's first component's prefix, so the CLI reads the agent's whole output rather than the 4 KB Azure returns inline. Azure runs several commands on one VM at once, and listing a VM's commands before creating one leaves a gap two callers share, so a ship or a final dump SHALL first claim the host atomically: an exclusive lease on `locks/<host>` in the environment's container, a path no host identity reaches, naming its holder and held from before the bundle upload or the dump through the health poll and any rollback. The lease SHALL be renewed while held and lapse within a minute of a holder that dies, so a claim recovers on its own; a caller that finds the host claimed SHALL wait within the window and then exit non-zero naming the holder, having changed nothing on the host, and a holder whose lease lapsed SHALL exit non-zero saying another run may have started. A ship whose health poll fails SHALL confirm it still holds the claim before it rolls back, rolling back nothing otherwise, and the rollback SHALL change the host only while the host still runs the release this ship made: each ship SHALL record a unique invocation on the host once its release is current, and a later ship of the same commit records its own. A ship's unpacking of its release, its release change and that record, and a rollback's check of it and its change of the release, SHALL run under one lock local to the VM, so neither interleaves with the other and no ship's cleanup removes a release another ship has unpacked but not yet made current. Each Run Command SHALL carry a name of its own, so two callers never share its output blobs. Before it starts a Run Command the CLI SHALL also wait, within the window, for any earlier vecten Run Command still running on the host, as one a cancelled run left behind. On Scaleway CI SHALL upload the bundle under `bundles/<host>/` in the environment's bucket and rewrite that host's pointer object to name its commit; a watcher that the VM's user data installs SHALL pull the bundle the pointer names, ship it with the same VM agent as on AWS, and write a status object with the outcome under the host's first component's prefix, which CI waits for, bounded by a window, before it polls the component's URL.

#### Scenario: Ship platform on AWS

- **WHEN** `ship` runs for the `platform` component of an AWS environment
- **THEN** the project is on that VM and the `platform` profile is running, with no inbound port other than 80 and 443 open
- **AND** the command returns only after `airflow.<domain>` answers

#### Scenario: Ship platform on Azure

- **WHEN** `ship` runs for the `platform` component of an Azure environment
- **THEN** the bundle is under `bundles/platform/` in the environment's container, a Run Command on the platform VM has run the agent, and its output and error are blobs under `platform/`
- **AND** the command returns only after the Run Command reports success and `airflow.<domain>` answers, with no inbound port other than 80 and 443 open

#### Scenario: Two ships of one Azure host start together

- **WHEN** a ship from the laptop and a ship from a workflow start on the same Azure host at the same moment
- **THEN** exactly one claims the host and runs the agent, its health poll and any rollback while the other waits
- **AND** the other starts only once the first releases the host, or exits non-zero naming the first as the holder when the window ends, having uploaded no bundle and started no command

#### Scenario: A ship that lost its claim

- **WHEN** an Azure ship's claim lapses during its health poll, another ship claims the host and succeeds, and then the first ship's poll fails
- **THEN** the first ship rolls nothing back and exits non-zero saying the claim lapsed, and the host keeps the second ship's release
- **AND** the same holds when the second ship is a retry of the same commit, or when the first ship's claim lapses only after its last check

#### Scenario: Azure host not ready

- **WHEN** `ship` runs for an Azure host whose VM agent or role assignments are not yet in effect, as right after the apply that created it
- **THEN** `ship` retries within the window, both creating the command and, inside it, downloading the bundle while the host's role on it reaches Blob Storage, and exits non-zero naming the host if the command never succeeds, never reporting success

#### Scenario: Ship mcp on Scaleway

- **WHEN** `ship` runs for the `mcp` component of a Scaleway environment
- **THEN** the bundle is uploaded under `bundles/mcp/` in the environment's bucket and the `mcp` host's pointer names its commit, the VM's watcher pulls it, restarts the `mcp` profile and writes its status object
- **AND** the command returns only after the status object reports success and `mcp.<domain>` answers

#### Scenario: Scaleway watcher never answers

- **WHEN** `ship` runs for a Scaleway host whose watcher writes no status object within the window, because the VM is still booting or holds no key yet
- **THEN** `ship` exits non-zero naming the host, and never reports success

### Requirement: Ship keeps the previous bundle

Every `ship` implementation SHALL keep the previous bundle, poll the component's URL, and restore the previous bundle when the poll fails.

#### Scenario: Poll fails

- **WHEN** a shipped bundle leaves the component's URL unanswered within the poll window
- **THEN** the previous bundle is restored and `ship` exits non-zero naming the component

### Requirement: Environment shape

Every environment SHALL have: the Postgres instances the profile requires; one VM per host with its own cloud identity; a secrets store and the identities GitHub Actions deploys and plans with, both created by `bootstrap`, which are an OIDC trust on AWS, user-assigned managed identities with GitHub federated credentials on Azure and, on Scaleway, whose IAM offers no OIDC federation, scoped API keys stored as GitHub secrets; an object storage bucket with a prefix per component, which on Azure is one Blob container in a storage account of the environment; DNS records for both built-in hostnames and for each bound service hostname, with TLS on each VM for the names it serves; and one network with inbound 80 and 443 only.

#### Scenario: Deployed environment on any cloud

- **WHEN** `deploy --env prod` completes on any supported cloud
- **THEN** every listed item exists for `prod`
- **AND** the only inbound ports open to the internet are 80 and 443, with 80 serving only the certificate challenge and a redirect

#### Scenario: Snowflake warehouse

- **WHEN** the project's warehouse is Snowflake
- **THEN** the `state` instance is still provisioned and no `warehouse` instance exists

#### Scenario: Two hosts, two certificates

- **WHEN** both components are deployed under the `standard` profile
- **THEN** each VM holds a Let's Encrypt certificate for its own hostname

#### Scenario: Service hostname certificate

- **WHEN** a bound service hostname's record exists and its host has been shipped
- **THEN** that host holds a Let's Encrypt certificate for the service hostname, and no other host does

### Requirement: State and warehouse are separate instances

Under the `standard` profile a `state` instance of the cloud's state class, which "Sizing tiers" names, SHALL hold `airflow` and `mcp_state` and no human login role, and for Postgres projects a `warehouse` instance sized by tier SHALL hold `warehouse` with the `analyst`, `loader`, `provisioner`, `impersonator` and person roles. Under `minimal` one instance SHALL hold all three databases, and SHALL take the warehouse class and storage of the tier when it holds `warehouse`.

#### Scenario: Person's role tries the state database

- **WHEN** a role the `mcp` component created for a person attempts to connect to `airflow` or `mcp_state`
- **THEN** the connection is refused, under `standard` because the role does not exist on the `state` instance and under `minimal` because CONNECT is revoked

#### Scenario: Warehouse restored from a snapshot

- **WHEN** the `warehouse` instance is restored to an earlier point in time under `standard`
- **THEN** the audit in `mcp_state` is unaffected

### Requirement: Every database is isolated on its instance

On every instance each database SHALL be owned by its own role and CONNECT SHALL be revoked from PUBLIC, so that a person's role, or `impersonator` wearing it, can reach `warehouse` and nothing else.

#### Scenario: Owner roles

- **WHEN** the databases are inspected after deploy
- **THEN** each has a distinct owner role and PUBLIC holds no CONNECT privilege on any of them

### Requirement: Managed Postgres names the impersonated person in its log

When `mcp` is a component and the warehouse is Postgres, the setup script SHALL create the `impersonator` login role with its credential at `mcp/impersonator` beside the `provisioner`. On AWS and Azure the `warehouse` instance SHALL be configured with a `log_line_prefix` that includes `%u` and `%a`, so every log line carries the session user and the application name. Scaleway's Managed Databases accept no `log_line_prefix`, so on Scaleway the instance SHALL keep the engine's settings, and the person SHALL be named by `application_name` in `pg_stat_activity` and by the MCP audit.

#### Scenario: Log line for an impersonated query

- **WHEN** a person's query runs through the MCP on a Postgres warehouse deployed on AWS or Azure
- **THEN** the corresponding log line shows `impersonator` as the user and the person's warehouse name as the application name

#### Scenario: Impersonated query on Scaleway

- **WHEN** a person's query runs through the MCP on a Postgres warehouse deployed on Scaleway
- **THEN** `pg_stat_activity` shows `impersonator` as the user and the person's warehouse name as the application name, and the MCP audit records the query under the person

#### Scenario: Impersonator provisioned by the setup script

- **WHEN** a Postgres project with `mcp` is shipped
- **THEN** `impersonator` exists with `LOGIN NOINHERIT` and no other attribute, holds no membership, and its credential is in the secrets store at `mcp/impersonator`

### Requirement: Secrets and bucket prefixes are scoped per VM

Each VM SHALL run under its own cloud identity. Every secret SHALL have an environment-variable-style name whose prefix picks its scope: `MCP_*` the `mcp` scope, `DEPLOY_*` the `deploy` scope, `ADMIN_*` the `admin` scope, `SETUP_*` the `setup` scope and any other name the `platform` scope, stored in the cloud secrets store as `vecten/<project>/<env>/<scope>/<NAME>`; on Scaleway that is the secret `<NAME>` at the path `/vecten/<project>/<env>/<scope>`; on Azure, which grants read per vault rather than per name prefix, each scope SHALL have a Key Vault of its own, `<prefix>-<scope>`, holding `<NAME>` with every `_` replaced by `-`, which is reversible because a secret name holds no `-`; Key Vault compares names without regard to case, so on Azure a name holding a lower-case letter or longer than 127 characters SHALL be refused naming the rule. The `setup` scope holds the database instances' admin credentials where the cloud does not manage them (Scaleway and Azure), and only the setup host reads it. The credentials this spec calls `mcp/provisioner` and `mcp/impersonator` are `MCP_PROVISIONER_PASSWORD` and `MCP_IMPERSONATOR_PASSWORD` in the `mcp` scope. The platform VM's identity SHALL read secrets in the `platform` scope only and write only the `platform/` bucket prefix; the MCP VM's identity SHALL read the `mcp` scope only, write only the `mcp/` prefix, and read the dbt DAG's build records `platform/dbt/built_commit`, `platform/dbt/build_finished_at` and `platform/dbt/built_relations.json`, and nothing else under `platform/`. On Azure each prefix rule SHALL be a role assignment on the environment's container with a condition on the blob path and on the prefix a listing request names, so a host lists only inside its own prefix; a host writes through a role `bootstrap` defines that holds blob data actions only, because Storage Blob Data Contributor also lets its holder delete the container, which no condition limits. Under `minimal` the one VM SHALL hold both. No VM SHALL read the `deploy` or `admin` scope; the CI deploy identity reads and writes every scope. The setup host SHALL also create, write and read back exactly the generated credentials named in "Databases are private and set up from the VM". Bundles SHALL be written only by CI. On Azure and Scaleway, where containers hold the VM's own identity or key and a right to create a secret's value is also a right to replace it, no VM SHALL be able to write Airflow's own secrets (`AIRFLOW_FERNET_KEY`, `AIRFLOW_API_SECRET_KEY`, `AIRFLOW_JWT_SECRET`, `AIRFLOW_ADMIN_PASSWORD` and `AIRFLOW_BASIC_AUTH_PASSWORD`): `ship` SHALL generate each one that has no value, under its own login and before the host's agent runs, SHALL leave one that has a value unchanged, and SHALL let one run at a time generate them. A contract test SHALL assert the boundary on every provider.

#### Scenario: Airflow's own secrets on Azure and Scaleway

- **WHEN** `vecten ship --env prod` runs on Azure or Scaleway for the platform's host and `AIRFLOW_FERNET_KEY` has a value while `AIRFLOW_JWT_SECRET` has none
- **THEN** `AIRFLOW_JWT_SECRET` gets a generated value before the agent runs, and `AIRFLOW_FERNET_KEY` stays as it was
- **AND** a write to either from a DAG on that host is refused by the cloud

#### Scenario: Two first ships at once

- **WHEN** two runs of `vecten ship` reach an environment whose Airflow secrets have no value at the same time
- **THEN** one of them generates the secrets, and both releases run with that one set

#### Scenario: Secret name picks the scope

- **WHEN** `vecten secret set MCP_ALERT_TOKEN --env prod` and `vecten secret set HUBSPOT_API_KEY --env prod` run for project `acme` on AWS
- **THEN** the first is stored as `vecten/acme/prod/mcp/MCP_ALERT_TOKEN` and the second as `vecten/acme/prod/platform/HUBSPOT_API_KEY`

#### Scenario: Secret name on Azure

- **WHEN** `vecten secret set HUBSPOT_API_KEY --env prod` runs on Azure
- **THEN** the value is stored as `HUBSPOT-API-KEY` in the environment's `platform` vault, and `vecten secret list --env prod` prints `HUBSPOT_API_KEY`

#### Scenario: Lower-case secret name on Azure

- **WHEN** `vecten secret set hubspot_key --env prod` runs on Azure
- **THEN** the command exits non-zero naming the upper-case rule, and nothing is written

#### Scenario: No VM reads deploy credentials

- **WHEN** code on any VM asks the secrets store for `DEPLOY_SNOWFLAKE_PRIVATE_KEY` or an `ADMIN_*` password
- **THEN** the request is refused by the cloud

#### Scenario: DAG code reads the provisioner credential

- **WHEN** code on the platform VM asks the secrets store for `mcp/provisioner` or `mcp/impersonator`
- **THEN** the request is refused by the cloud

#### Scenario: Platform VM writes the MCP bundle

- **WHEN** code on the platform VM writes to the `mcp/` bucket prefix
- **THEN** the write is refused by the cloud

#### Scenario: MCP VM reads past the build records on Azure

- **WHEN** code on an Azure MCP VM reads `platform/dbt/built_commit`, `platform/dbt/build_finished_at` and `platform/dbt/built_relations.json`, and then a run's results under `platform/dbt/runs/`
- **THEN** the three reads succeed and the last is refused by Azure

#### Scenario: Container deletion from a host on Azure

- **WHEN** code on an Azure platform VM tries to delete the environment's container
- **THEN** Azure refuses the request

#### Scenario: Listing outside the host's prefix on Azure

- **WHEN** code on an Azure platform VM lists the environment's container with no prefix, or with the prefix `mcp/`
- **THEN** Azure refuses the listing

### Requirement: Scaleway scopes with a per-VM key

On Scaleway, which has no instance identity, each VM SHALL sign with an API key of its own IAM application, scoped to that VM's secret scopes and bucket prefixes in the environment's resources project and to nothing in its state project. `bootstrap` SHALL create the application, its policy and its key with an expiry, and store the key in the `deploy` scope. `deploy` SHALL hand the key to the VM through the server's instance metadata, set through the Instances API and never through Terraform, wait for the VM's watcher to acknowledge it, then delete it from the metadata, so neither Terraform state nor the user data Terraform sets ever holds it. The VM SHALL keep the key in a root-only file, and the runbook SHALL name this as the one place a long-lived key sits on a disk. A rerun of `bootstrap` within 30 days of a key's expiry SHALL rotate it, keeping the old key valid until the VM has acknowledged the new one.

#### Scenario: Scaleway platform VM

- **WHEN** code on a Scaleway platform VM uses the VM's key to read `mcp/provisioner`
- **THEN** the request is refused by Scaleway IAM

#### Scenario: Key handed over outside Terraform

- **WHEN** `deploy` hands a Scaleway VM its key
- **THEN** the key sits in that server's metadata only until the VM acknowledges it
- **AND** no Terraform state, plan or user data that Terraform sets holds it

#### Scenario: Key never acknowledged

- **WHEN** a Scaleway VM does not acknowledge its key within the window
- **THEN** `deploy` exits non-zero naming the host, and the key is deleted from the server's metadata all the same

### Requirement: Databases are private and set up from the VM

No managed Postgres instance SHALL be reachable from the internet, unless `database_public_cidrs` in tfvars opts in, and then only from the address ranges it lists. On Azure an instance SHALL be created in public-access mode with public network access disabled and reached through a private endpoint in the environment's network, because Azure fixes a server's network mode at creation and a server joined to a subnet can never open a public endpoint; the opt-in SHALL enable public access with a firewall rule per listed range, and clearing it SHALL disable public access again, both as in-place updates. Without the opt-in, `deploy` SHALL confirm after the apply that every server reports public access `Disabled`, and SHALL exit 4 naming any server that reports another state or none, before it changes any server's admin password. The databases, their owner roles, `loader`, `analyst`, `provisioner`, `impersonator`, the `REVOKE CONNECT` on every database and the provisioner's default privileges SHALL be created by an idempotent setup script that `ship` runs on the setup host with each instance's master credential, never by the Terraform module and never from a GitHub-hosted runner. The setup host SHALL be the MCP VM when `mcp` is a component, else the platform VM, and the one VM under `minimal`; it SHALL be the only VM that reads the instances' master credentials, so the VM running DAG code holds none when an MCP VM exists, and `ship` SHALL ship it before the other hosts. The setup host SHALL generate the database credentials the stack uses, `AIRFLOW_DB_PASSWORD`, `LOADER_PASSWORD`, `MCP_STATE_DB_PASSWORD`, `MCP_PROVISIONER_PASSWORD` and `MCP_IMPERSONATOR_PASSWORD`, each when its component and warehouse are present, store them in the secrets store and read them back on later ships, so a replaced instance gets the same credentials; its identity SHALL create, write and read exactly those names. On AWS the `log_line_prefix` SHALL be set by the module in the instance's parameter group, because RDS accepts server parameters only there; on Azure by the module as a server configuration; the Scaleway module sets none.

#### Scenario: Instance from the internet

- **WHEN** a connection is attempted to either instance from outside the environment's network while `database_public_cidrs` is empty
- **THEN** it is refused

#### Scenario: Opt-in on Azure changes the server in place

- **WHEN** `database_public_cidrs` is set, or later emptied, on an Azure environment and `deploy --env prod` runs
- **THEN** the plan updates the Flexible Server in place and adds or removes its firewall rules, and destroys or replaces no instance

#### Scenario: Setup is repeatable

- **WHEN** `ship` runs the setup script a second time
- **THEN** every role, database and privilege is unchanged and the script exits 0

#### Scenario: Master credential on the setup host only

- **WHEN** a project with both components is deployed under `standard`
- **THEN** the MCP VM's identity reads the instances' master secrets and writes the generated credentials
- **AND** the platform VM's identity is refused on the master secrets

### Requirement: Admin access goes through a tunnel or an opt-in endpoint

Admin access from a laptop SHALL go through a tunnel the cloud offers, SSM port forwarding on AWS. Scaleway offers no SSH and no run-command API to tunnel through; Azure's Run Command carries no stream, and its tunnel service, Bastion, is billed per environment at several times a small environment's cost; so admin access on both SHALL go through the instances' public endpoint and SHALL accept SCRAM authentication only; on Scaleway it SHALL verify the server against the instance's own certificate authority, and on Azure, whose server certificates chain to a public root, it SHALL verify the server's name and chain (`verify-full`) against the public CA bundle supplied by `certifi`. On every cloud a public endpoint with an address allow-list SHALL be an explicit opt-in in tfvars, `database_public_cidrs`, and the first deploy after the opt-in is cleared SHALL leave no public endpoint.

#### Scenario: Admin from the laptop on AWS

- **WHEN** `vecten user add-admin jane --env prod` runs on AWS
- **THEN** it reaches the `warehouse` instance through the cloud's tunnel and the master credential, and no public endpoint exists

#### Scenario: Admin on Scaleway without the opt-in

- **WHEN** `vecten user add-admin jane --env prod` runs on Scaleway while `database_public_cidrs` is empty
- **THEN** it exits non-zero naming `database_public_cidrs`, and creates nothing

#### Scenario: Admin on Scaleway with the opt-in

- **WHEN** `vecten user add-admin jane --env prod` runs on Scaleway after a deploy with `database_public_cidrs` listing the laptop's address
- **THEN** it connects to the `warehouse` instance's public endpoint with the server verified against the instance's certificate authority and SCRAM authentication, and the endpoint admits only the listed ranges

#### Scenario: Admin on Azure without the opt-in

- **WHEN** `vecten user add-admin jane --env prod` runs on Azure while `database_public_cidrs` is empty
- **THEN** it exits non-zero naming `database_public_cidrs`, and creates nothing

#### Scenario: Admin on Azure with the opt-in

- **WHEN** `vecten user add-admin jane --env prod` runs on Azure after a deploy with `database_public_cidrs` listing the laptop's address
- **THEN** it connects to the `warehouse` instance's public endpoint with `verify-full` against the `certifi` CA bundle and SCRAM authentication, and the endpoint admits only the listed ranges

#### Scenario: Opt-in cleared

- **WHEN** `database_public_cidrs` is emptied and `deploy --env prod` runs
- **THEN** no instance of the environment has a public endpoint

### Requirement: Backups, deletion protection and a final snapshot

Every managed Postgres instance SHALL have automated backups kept seven days, with point-in-time recovery where the cloud offers it (AWS and Azure; Scaleway's Managed Databases keep daily backups instead), and `prod` instances SHALL have deletion protection where the cloud offers it. Scaleway's Managed Databases and Azure's Flexible Servers offer none (an Azure resource lock would need rights that let CI lift its own guard), so there `deploy` SHALL refuse with exit 4, naming the instance and applying nothing, a cloud-root plan that deletes or replaces a database instance, and the final snapshot `destroy` takes is the databases' guard on destroy; the runbook SHALL describe replacing an instance by hand after a snapshot. `destroy` SHALL take a final snapshot of each instance and print its identifier before destroying, unless `--delete-data <env>` is given with the environment name. Where the cloud deletes snapshots on a date of its own (Scaleway keeps one at most 365 days and accepts no later date), `destroy` SHALL report that date and how to keep the data longer. Azure deletes a dropped server's backups within days, so there the final snapshot SHALL be a logical dump: `destroy` SHALL run `pg_dump` in custom format for each database on each instance, and `pg_dumpall --roles-only --no-role-passwords` for each instance, whose roles the dumps' grants name, on the setup host, through Run Command with the master credential, and stream each dump into the `backups` container of a storage account in the state resource group, which outlives the environment and on which no CI identity holds a role, under `<project>/<env>/<timestamp>/`, through a token `destroy` mints under the operator's login that can create and write blobs under that path only, for a few hours, and can neither read nor delete; the printed identifiers SHALL be the dumps' blob paths, and there is no expiry date to report. If the setup host does not answer, a dump fails, or a dump is missing or empty afterwards, `destroy` SHALL exit 4 naming the instance and destroy nothing. The runbook SHALL state the dump's measured rate and the manual path for a warehouse too large to dump within the command's window. Before any snapshot, `destroy` SHALL refuse with exit 4 while another run holds a root's Terraform state lock, naming who holds it, since when and the lock object. The runbook SHALL hold a restore section; on Azure it restores each instance's roles with `psql`, then `pg_restore`s the dumps into a server `deploy` created, rather than from a point in time or a snapshot.

#### Scenario: Destroy keeps a snapshot

- **WHEN** `destroy --env prod --confirm prod` runs
- **THEN** a final snapshot of each instance exists and its identifier is printed before resources are destroyed

#### Scenario: Scaleway final snapshots expire

- **WHEN** `destroy --env prod --confirm prod` runs on Scaleway
- **THEN** the result names the date Scaleway deletes each final snapshot, and the message says to restore a snapshot and take a new one to keep the data past it

#### Scenario: Azure final dump

- **WHEN** `destroy --env prod --confirm prod` runs on Azure for a Postgres project with both components under `standard`
- **THEN** a dump of `warehouse`, of `airflow` and of `mcp_state` exists under `<project>/prod/<timestamp>/` in the `backups` container, each blob path is printed before resources are destroyed, and the backups account remains after the destroy

#### Scenario: Azure dump fails

- **WHEN** `destroy --env prod --confirm prod` runs on Azure and the setup host does not answer, or a dump exits non-zero
- **THEN** the command exits 4 naming the instance, and nothing is destroyed

#### Scenario: Overlapping destroy

- **WHEN** `destroy --env prod --confirm prod` starts while an earlier destroy of `prod` still holds the state lock
- **THEN** it exits 4 having taken no snapshot and run no Terraform

#### Scenario: Explicit data deletion

- **WHEN** `destroy --env sandbox --confirm sandbox --delete-data sandbox` runs
- **THEN** no snapshot is taken

#### Scenario: Database replacement refused on Scaleway

- **WHEN** `deploy --env prod` runs on Scaleway and the plan replaces or deletes a database instance
- **THEN** the command exits 4 naming the instance, and nothing is applied

#### Scenario: Database replacement refused on Azure

- **WHEN** `deploy --env prod` runs on Azure and the plan replaces or deletes a Flexible Server
- **THEN** the command exits 4 naming the instance, and nothing is applied

#### Scenario: Restore

- **WHEN** the restore section of the runbook is followed for `warehouse`
- **THEN** the instance is restored to the chosen point in time on AWS or Azure, or to the chosen snapshot on Scaleway, and the `state` instance is untouched

#### Scenario: Restore after a destroy

- **WHEN** the restore section is followed after `destroy` under `standard` with the `mcp` component
- **THEN** `warehouse` and `state` are both restored from what `destroy` kept, the final snapshots on AWS and Scaleway and the dumps with `pg_restore` on Azure, and the MCP starts against them

#### Scenario: Restored RDS instance without a managed master secret

- **WHEN** Terraform is pointed at a restored AWS instance whose RDS-managed master secret is not turned on
- **THEN** Terraform refuses, naming the instance and the command that turns the secret on

### Requirement: Base images are published, the project layer is built on the VM

Vecten SHALL publish the Airflow and MCP base images to a public registry at each release, pinned in the versions table, each tag holding linux/amd64 and linux/arm64. `ship` SHALL build the thin project layer on the VM on top of the base image. For each image the layer SHALL first install, as root, the operating-system packages `[dependencies.<component>] system` declares, through the base image's own package manager, and SHALL then install, as the image's own user, the Python packages that component's lock pins: `requirements-airflow.lock` for the Airflow image and `requirements-mcp.lock` for the MCP image. A project with no lock files and no `[dependencies]` Python requirement SHALL install its connectors' dependencies unlocked, as before; one that declares a `[dependencies]` Python requirement without lock files SHALL be refused, naming `vecten lock`. The build SHALL refuse a lock whose recorded inputs differ from what `vecten.toml`, `requirements.txt` and `extensions.lock.json` now give, naming `vecten lock`. A lock without a recorded inputs line is checked by the earlier name-by-name rule. No per-project registry SHALL be required.

The MCP base image SHALL hold every third-party distribution at the version the repository's lockfile pins, the versions CI tests against, and its build SHALL fail rather than resolve anew when the lockfile does not match the workspace's package metadata. The Airflow base image SHALL resolve the platform packages against the distributions its pinned upstream image installs, since the lockfile holds no Airflow. Neither image's build SHALL leave behind an installer that the image would not hold without it; the MCP image SHALL keep pip, which the project layer installs with. The project layer SHALL leave no package-manager index behind.

#### Scenario: Extension added

- **WHEN** a project adds an extension and ships
- **THEN** the VM builds a project layer holding it on top of the pinned base image and the profile starts with it

#### Scenario: Different packages per image

- **WHEN** a project's `[dependencies.platform] python` lists `polars` and its `[dependencies.mcp] python` lists `rapidfuzz`, and it ships after `vecten lock`
- **THEN** the Airflow image's layer holds `polars` and not `rapidfuzz`, and the MCP image's holds `rapidfuzz` and not `polars`

#### Scenario: Operating-system package

- **WHEN** `[dependencies.platform] system = ["libgomp1"]` and the project ships
- **THEN** the Airflow image's layer holds `libgomp1`, installed before the Python packages, no apt list files remain, and the Airflow services run as the image's own user

#### Scenario: Invalid system package name

- **WHEN** `[dependencies.platform] system` holds `"libgomp1; curl evil.example"`
- **THEN** loading `vecten.toml` fails with the configuration error code naming the entry, and no Dockerfile is written

#### Scenario: Stale lock

- **WHEN** a person adds a package to `[dependencies.mcp] python` and runs `vecten up` without `vecten lock`
- **THEN** `up` exits non-zero naming `requirements-mcp.lock` and `vecten lock`, and nothing is built

#### Scenario: Laptop on Apple Silicon

- **WHEN** a person runs `vecten up` from the published package on an arm64 Mac, with no checkout and no locally built base images
- **THEN** the project layer builds on the arm64 image of the pinned base image and the stack starts

#### Scenario: Published tag missing a platform

- **WHEN** a release's published `vecten-airflow` or `vecten-mcp` tag lacks linux/amd64 or linux/arm64
- **THEN** the release check exits non-zero, naming the tag and the platform it lacks, and the release does not proceed

#### Scenario: MCP image holds the locked versions

- **WHEN** the MCP base image built from a commit is inspected
- **THEN** every installed distribution other than `vecten-mcp`, `vecten-shared` and pip is at the version that commit's lockfile pins

#### Scenario: Stale lockfile

- **WHEN** the MCP base image is built from a checkout whose lockfile no longer matches a member's declared dependencies
- **THEN** the build fails, naming the lockfile, and no image is tagged

#### Scenario: No installer left behind

- **WHEN** either base image is inspected
- **THEN** the MCP image holds no uv, and the only uv in the Airflow image is the one its upstream image ships

### Requirement: Secrets never sit in Terraform state

The managed Postgres master password SHALL be managed by the cloud where offered (RDS on AWS). Otherwise (Scaleway and Azure) Terraform SHALL generate it in memory during the apply, from an ephemeral resource, and hand it to the instance and to its `SETUP_*` secret through write-only arguments, so neither the state nor a plan holds it; raising the instance's password version in tfvars SHALL set a new password on the instance and in its secret together. On Scaleway and Azure the secret SHALL be the truth: after every apply `deploy` SHALL set each instance's administrator to the password its `SETUP_*` secret holds, through the cloud's database API, before it ships and, on Scaleway, before it hands any VM its key. The provisioner and impersonator credentials SHALL be generated by the setup script on the VM, never by Terraform. The state bucket SHALL be private and versioned, and encrypted where the cloud offers it. The Snowflake Terraform credential, `DEPLOY_SNOWFLAKE_USER` and `DEPLOY_SNOWFLAKE_PRIVATE_KEY` in the `deploy` scope, SHALL live in the cloud secrets store and be read by the apply workflow under its deploy identity.

#### Scenario: State inspected

- **WHEN** the Terraform state is read
- **THEN** it holds no database password, provisioner or impersonator credential, and on Scaleway no VM key

#### Scenario: Scaleway apply stopped between the instance and its secret

- **WHEN** a Scaleway apply sets an instance's admin password and fails before writing its `SETUP_*` secret version, and the next `deploy --env prod` writes the secret version with a new password
- **THEN** after that deploy the instance and the secret hold the same password

#### Scenario: Azure apply stopped between the instance and its secret

- **WHEN** an Azure apply sets an instance's admin password and fails before writing its `SETUP_*` secret version, and the next `deploy --env prod` writes the secret version with a new password
- **THEN** after that deploy the instance and the secret hold the same password

### Requirement: Sizing tiers

A `size` of `small`, `medium` or `large`, derived from `users`, SHALL select, from a table in the package, the MCP VM class, the `warehouse` instance class and storage, the Snowflake warehouse size, and the per-tier connection budget on each cloud. The platform VM SHALL default to `small`, because it scales with concurrent syncs, not users, and SHALL be overridable in tfvars. The `state` instance SHALL be the smallest class that holds the state databases' connections, on every tier: `db.t4g.micro` on AWS, `DB-PLAY2-NANO` on Scaleway, whose smaller `DB-PLAY2-PICO` admits too few, and `B_Standard_B2s` on Azure, whose smaller `B_Standard_B1ms` admits 50 connections. Under `minimal` on a Postgres project with the platform, the `state` instance holds the warehouse and SHALL take the tier's warehouse storage and the tier's minimal class, which is the warehouse class on AWS and on Scaleway and Azure the warehouse class or, where that class is smaller than the state class, the state class, because the tier's connection budget is sized for that class and the state databases share it. Under `minimal` the one VM SHALL have at least 8 GB (`DEV1-L` on Scaleway), and a project under `minimal` SHALL cost no more than the same project under `standard`.

#### Scenario: Tier applied

- **WHEN** `deploy --env prod` runs with `size = "medium"` for a project with both components
- **THEN** the MCP VM and the `warehouse` instance are the medium entries of the package table for that cloud
- **AND** the platform VM is the small entry and the `state` instance the cloud's state class

#### Scenario: Connection budget

- **WHEN** the `large` tier is deployed with its documented user count
- **THEN** the pool caps sum to less than the instance's connection limit

### Requirement: Pools fit the connection budget, storage grows

Per-person connection pools and the Airflow pool SHALL be capped so their sum fits the tier's connection budget. Storage auto-grow SHALL be enabled on AWS and Azure; Scaleway SHALL get a fixed volume per tier. Changing `size` and running `deploy` SHALL resize in place. On Azure, whose provider replaces a server asked for less storage than it holds, `deploy`, the pull-request plan included, SHALL read each existing server's storage through the environment group, which the plan identity reads, and ask for the larger of that and the tier's, so a larger tier grows the disk and a disk auto-grow raised keeps its size.

#### Scenario: Resize

- **WHEN** `size` changes from `small` to `medium` and `deploy --env prod` runs
- **THEN** the plan shows the VM and instance class changes and no resource is destroyed

#### Scenario: Azure storage never shrinks

- **WHEN** `size` changes from `small` to `medium` on Azure, and separately when auto-grow has already raised a server past its tier's storage
- **THEN** the first plan grows the warehouse server to the `medium` storage in place, and the second asks for the storage the server holds, so no server is replaced

### Requirement: Per-cloud services

Each module SHALL use these services: AWS: EC2 with Elastic IP, RDS, Secrets Manager, S3, Route 53. Scaleway: Instance with flexible IP, Managed Database for PostgreSQL, Secret Manager, Object Storage, Domains and DNS. Azure: Virtual Machine with a static public IP, Azure Database for PostgreSQL flexible server, Key Vault, Blob Storage, Azure DNS.

#### Scenario: AWS resources

- **WHEN** the AWS module is applied
- **THEN** each VM is an EC2 instance with an Elastic IP, Postgres is RDS, secrets are in Secrets Manager, the bucket is S3 and the records are in Route 53

#### Scenario: Scaleway resources

- **WHEN** the Scaleway module is applied
- **THEN** each VM is an Instance with a flexible IP, Postgres is Managed Database for PostgreSQL, secrets are in Secret Manager, the bucket is Object Storage and the records are in Domains and DNS

#### Scenario: Azure resources

- **WHEN** the Azure module is applied
- **THEN** each VM is a Virtual Machine with a static public IP, Postgres is a flexible server, secrets are in Key Vault, the bucket is a Blob container and the records are in Azure DNS

### Requirement: Identical module outputs

Every cloud module SHALL expose the same set of Terraform outputs, and the provider SHALL build connection strings and locate each VM, the bucket and the secrets store from those outputs alone.

#### Scenario: Output parity

- **WHEN** the three modules' outputs are compared
- **THEN** the output names and types are identical

#### Scenario: Connection string from outputs

- **WHEN** the provider is asked for the `warehouse` connection of a deployed environment
- **THEN** it is built from module outputs without querying the cloud API

### Requirement: Snowflake layout per environment

A Snowflake project SHALL choose, through `[warehouse] shared_account` in `vecten.toml`, whether its environments' Snowflake accounts may hold anything besides one environment; it SHALL default to `false`. `deploy` SHALL record the value an environment was first deployed with under `[environments.<env>]` as `snowflake_shared_account`, after the deploy workflow succeeds, leaving it unset on dispatch or workflow failure, read an environment with no record as deployed with `false`, and refuse in `deploy` and `ship`, naming the recorded value and the migration, an environment whose record differs from the setting, unless the setting is `true` and the recorded fixed environment's account holds no other environment of the project. `shared_account` SHALL be refused on a project without the `platform` component.

Before applying any root, deploy SHALL refuse a saved plan that would rename an existing database, warehouse, role, or loader user managed by the scaffolded Snowflake module and explain how to record its existing layout. Project-owned resources in the same root do not establish the Vecten layout.

#### Scenario: Default

- **WHEN** a Snowflake project with no `shared_account` setting deploys `prod`
- **THEN** every Snowflake object carries the name "Fixed Snowflake names" lists, and `[environments.prod]` records `snowflake_shared_account = false`

#### Scenario: Dispatch refused

- **WHEN** `deploy --env prod` runs for the first time with `shared_account = true` and `gh workflow run` fails, so no run exists
- **THEN** it exits non-zero and `[environments.prod]` records no layout, so `shared_account` may still be changed

#### Scenario: First workflow unsuccessful

- **WHEN** `deploy --env prod` runs for the first time with `shared_account = true` and the dispatched workflow fails
- **THEN** it exits non-zero and `[environments.prod]` records no layout, so `shared_account` may still be changed

#### Scenario: Setting changed after the first deploy

- **WHEN** `prod` was deployed with `shared_account = false`, its account is also named by `deploy/envs/dev.tfvars`, `shared_account` is set to `true`, and `deploy --env prod` runs
- **THEN** it exits non-zero before any Terraform runs, naming the recorded layout and saying that moving an environment to a shared account is a new deployment

#### Scenario: Fixed prod beside a shared dev in another account

- **WHEN** `prod` was deployed with fixed names in account `ACME-PROD`, `shared_account` is then set to `true`, and `dev` is deployed in account `ACME-SHARED`
- **THEN** `dev` deploys with suffixed names, `prod` keeps its fixed names, and both deploy without refusal

#### Scenario: MCP-only project

- **WHEN** `shared_account = true` is set in a project whose `components` is `["mcp"]`
- **THEN** every command reading `vecten.toml` exits non-zero naming `shared_account` and the `platform` component

#### Scenario: Workflows launched from GitHub

- **WHEN** the first workflow created shared-account objects and another checkout proposes fixed names
- **THEN** CI refuses the saved plan before applying any root, including when the checkout has no layout record

#### Scenario: First workflow refused before apply

- **WHEN** a first workflow failed before creating a Snowflake object
- **THEN** the operator can correct the layout and run deploy again

#### Scenario: Workflow failed after creating a role

- **WHEN** a failed workflow left a fixed loader role in state and the next checkout proposes a suffixed role
- **THEN** deploy refuses before applying any root and explains how to keep the fixed layout by recording `snowflake_shared_account = false` under that environment and pushing the change

### Requirement: One source for Snowflake names

One function in `vecten-shared` SHALL derive every name Vecten gives an object in Snowflake from `vecten.toml`, the environment's name and its account, and the Snowflake root, the platform, the MCP and the CLI SHALL take the names from it rather than spell any. Names SHALL be upper case with hyphens as underscores, the loader's user and role SHALL share one name, and every object the Snowflake root creates SHALL carry the comment `vecten <project> <env>`.

#### Scenario: No name spelled outside the function

- **WHEN** the runtime packages and the CLI are searched for a Snowflake role, user or integration name
- **THEN** none is found outside the naming function and its tests

### Requirement: Fixed Snowflake names

Without a shared account the database SHALL be `[warehouse] database` or the project name, the warehouse `<PROJECT>_<ENV>_WH`, the roles `ANALYST`, `LOADER` and `PROVISIONER`, the users `LOADER` and `VECTEN_PROVISIONER`, the security integration `VECTEN_EXTERNAL_OAUTH` and the procedures' schema `<DATABASE>.VECTEN_ACCESS`, and group roles and person and service users SHALL carry no suffix.

#### Scenario: Existing names kept

- **WHEN** the names are derived for project `acme`, environment `prod`, with fixed names and no `[warehouse] database`
- **THEN** they are exactly `ACME`, `ACME_PROD_WH`, `ANALYST`, `LOADER`, `PROVISIONER`, `VECTEN_PROVISIONER` and `VECTEN_EXTERNAL_OAUTH`

### Requirement: Suffixed Snowflake names in a shared account

With a shared account, where `BASE` is `[warehouse] database` or the project name and `ENV` the environment's name, both upper case with hyphens as underscores, the database SHALL be `<BASE>_<ENV>`, the warehouse `<BASE>_<ENV>_WH`, the procedures' schema `<BASE>_<ENV>.VECTEN_ACCESS` and the authentication policy `<BASE>_<ENV>.VECTEN_ACCESS.MCP_SIGN_IN`, and every account-level name SHALL end in the environment's suffix `_<BASE>_<ENV>`: the roles `ANALYST_<BASE>_<ENV>`, `LOADER_<BASE>_<ENV>` and `PROVISIONER_<BASE>_<ENV>`, the users `LOADER_<BASE>_<ENV>` and `PROVISIONER_<BASE>_<ENV>`, the integration `EXTERNAL_OAUTH_<BASE>_<ENV>`, a group's role `<GROUP>_<BASE>_<ENV>` and a principal's user `<WAREHOUSE NAME>_<BASE>_<ENV>`. `deploy` SHALL refuse an environment name holding a hyphen and a suffix longer than 64 characters. `deploy` SHALL record the `BASE` a shared environment was first deployed with under `[environments.<env>]` as `snowflake_base`; the environment's names SHALL keep that `BASE`, and `deploy` and `ship`, its `--check` included, SHALL refuse the environment while `[warehouse] database` or the project name gives another, before any Terraform runs, any workflow is dispatched or any host is shipped.

#### Scenario: Names in a shared account

- **WHEN** the names are derived for project `acme`, environment `dev`, with a shared account
- **THEN** the database is `ACME_DEV`, the warehouse `ACME_DEV_WH`, the roles `ANALYST_ACME_DEV`, `LOADER_ACME_DEV` and `PROVISIONER_ACME_DEV`, the users `LOADER_ACME_DEV` and `PROVISIONER_ACME_DEV`, and the integration `EXTERNAL_OAUTH_ACME_DEV`

#### Scenario: Base changed after the first deploy

- **WHEN** `prod` was first deployed with a shared account and `[warehouse] database = "acme"`, `database` is then set to `lake`, and a push runs the ship workflow
- **THEN** `ship --env prod --check` exits non-zero naming `ACME` and `LAKE`, no host is shipped, and `deploy --env prod` refuses the same way; the environment's names still end in `_ACME_PROD`

#### Scenario: Environment name with a hyphen

- **WHEN** `deploy --env dev-2` runs with a shared account
- **THEN** it exits non-zero before any Terraform runs, naming the hyphen and suggesting `dev2`

#### Scenario: Name taken by another project

- **WHEN** a role the Snowflake root would create already exists in the account
- **THEN** the apply fails naming the role, and the existing role is neither altered nor granted

### Requirement: Snowflake account per environment

Each environment's Snowflake account SHALL be `snowflake_account` in its `deploy/envs/<env>.tfvars`, and `deploy` SHALL refuse `prod` when that differs from `[warehouse] account` in `vecten.toml`. `ship` SHALL hand the environment's account to every host it ships, so the platform and the MCP connect to the environment's own account. With fixed names `deploy` SHALL refuse an environment whose account another environment's tfvars also name; with a shared account it SHALL refuse an environment whose account a fixed-name environment of the project names.

#### Scenario: Two environments in two accounts

- **WHEN** `shared_account` is `false`, `deploy/envs/prod.tfvars` names `ACME-PROD` and `deploy/envs/dev.tfvars` names `ACME-DEV`
- **THEN** both deploy, and `dev`'s loader and MCP connect to `ACME-DEV`

#### Scenario: Two fixed-name environments in one account

- **WHEN** `shared_account` is `false` and `deploy/envs/dev.tfvars` names the account `prod.tfvars` names
- **THEN** `deploy --env dev` exits non-zero before any Terraform runs, naming both files and `shared_account`

#### Scenario: Two environments in one shared account

- **WHEN** `shared_account` is `true` and `dev` and `prod` both name `ACME-SHARED`
- **THEN** both deploy, each with its own database, warehouse, roles and loader user

### Requirement: Snowflake module

When the warehouse is Snowflake, `deploy` SHALL also apply a Snowflake module that creates, in the account the environment's tfvars name, a database, the schemas named by the convention, an `analyst` role, a `loader` role and service user used by dlt and dbt, a `provisioner` role when `mcp` is a component, and a warehouse sized by the tier with auto-suspend, each named as "One source for Snowflake names" derives it. Each environment's Snowflake root SHALL keep its own state, so applying or destroying one environment changes no object of another. `destroy` SHALL keep the Snowflake database unless `--delete-data <env>` is given. With a shared account `--delete-data` SHALL refuse while the environment's `provisioner` owns any user or role, printing the statements that drop them, the provisioner user and the security integration; it SHALL find them by ownership, never by a name pattern. The runbook SHALL state whether the environment's account may hold anything else and name the environment's objects.

#### Scenario: Snowflake project deploy

- **WHEN** `deploy --env prod` runs for a Snowflake project with both components
- **THEN** the cloud module and the Snowflake module are both applied
- **AND** the database holds `staging`, `snapshots`, `core` and `marts` schemas, and the environment's `analyst`, `loader` and `provisioner` roles and warehouse exist

#### Scenario: Postgres project deploy

- **WHEN** `deploy --env prod` runs for a Postgres project
- **THEN** no Snowflake module is applied

#### Scenario: One environment per Snowflake account

- **WHEN** the runbook of a Snowflake project without a shared account is read
- **THEN** it states that the environment's account holds this one environment and nothing else of the same names, and names the fixed roles, users, integration and database

#### Scenario: Runbook with a shared account

- **WHEN** the runbook of a Snowflake project with a shared account is read
- **THEN** it names the environment's suffix and its suffixed objects, the authentication policy, the cleanup that data deletion needs, and advises one deploy user per environment

#### Scenario: Destroy keeps the Snowflake database

- **WHEN** `destroy --env prod --confirm prod` runs for a Snowflake project
- **THEN** the Snowflake module is not destroyed and the result says it kept the database

#### Scenario: Destroy one environment of a shared account

- **WHEN** `dev` and `prod` share an account and `destroy --env dev --confirm dev --delete-data dev` runs after an administrator dropped the users and roles `dev`'s provisioner owned
- **THEN** `dev`'s database, warehouse, roles and loader user are gone, and every object of `prod` is unchanged

#### Scenario: Data deletion while people remain

- **WHEN** `destroy --env dev --confirm dev --delete-data dev` runs with a shared account while `PROVISIONER_ACME_DEV` owns the user `JANE_DOE_ACME_DEV`
- **THEN** it exits non-zero before any Terraform runs, and prints a `DROP USER "JANE_DOE_ACME_DEV"` and the statements that drop `dev`'s provisioner user, its database-qualified MCP sign-in policy and then its integration, for an administrator to run in order
- **AND** it explains that an ACCOUNTADMIN who confirms the environment database was already dropped skips only the policy drop and continues with the integration

### Requirement: Provisioner and admin roles

When `mcp` is a component, the setup script `ship` runs SHALL create the `provisioner` role with the scope the identity contract states and store its credential in the secrets store at `mcp/provisioner`. `admin_<firstname>` warehouse accounts SHALL be created only by `vecten user add-admin <firstname>` over the master credential, through the admin access path "Admin access goes through a tunnel or an opt-in endpoint" states, never by the `mcp` component.

#### Scenario: Provisioner after ship

- **WHEN** `ship` completes for a project with `mcp` in `components`
- **THEN** the warehouse holds a `provisioner` role with no grant beyond the identity contract's scope
- **AND** its credential is readable only from `mcp/provisioner` by the MCP VM's identity

#### Scenario: Admin account

- **WHEN** `vecten user add-admin jane` runs with the master credential available
- **THEN** the warehouse holds `admin_jane` with full administrative rights: `rds_superuser` on AWS, `azure_pg_admin` on Azure, and on Scaleway, whose Managed Databases grant no superuser, membership in the roles that own and load every warehouse object
- **AND** the `mcp` component has no record of it

#### Scenario: Platform-only project

- **WHEN** `ship` runs for a project without `mcp` in `components`
- **THEN** no `provisioner` role is created

### Requirement: MCP inputs stored only in the secrets store

For a project with `mcp` in `components`, the deploy SHALL store the provisioner credential at `mcp/provisioner` in the environment's secrets store, and nowhere else. It MUST NOT appear in Terraform state outputs, container images or logs.

#### Scenario: Secrets placed

- **WHEN** the deploy completes
- **THEN** `mcp/provisioner` exists in the secrets store
- **AND** its value appears in no Terraform output, built image or deploy log

### Requirement: One warehouse per deployment

A deployment SHALL serve exactly one warehouse, Postgres or Snowflake, chosen at `init`. A second warehouse MUST be a second deployment.

#### Scenario: Second warehouse configuration

- **WHEN** `vecten.toml` or the tfvars name two warehouse configurations
- **THEN** the deploy rejects the input and states that a second warehouse is a second deployment

### Requirement: Encryption and transport defaults

Every cloud module SHALL enable encryption at rest on every managed Postgres instance, and every hostname SHALL be served over TLS. Container images MUST contain no secrets.

#### Scenario: Image inspection

- **WHEN** the built images are inspected
- **THEN** they hold no credential, key or token

#### Scenario: Plain HTTP

- **WHEN** a client requests `http://mcp.<domain>/`
- **THEN** it is redirected to HTTPS and nothing but the certificate challenge is served over plain HTTP

### Requirement: Per-environment configuration and state

Each environment SHALL have its own `deploy/envs/<env>.tfvars`, carrying domain and DNS zone, region, GitHub repository, components and profile, and the Snowflake account for Snowflake projects, and its own Terraform state in a per-environment bucket in the chosen cloud's object storage. The same file SHALL carry the environment's optional settings, among them `platform_size`, `root_volume_size_gb` and `dags_paused_at_creation`. `ship` SHALL read the last of these, and Terraform does not use it. On Scaleway that bucket SHALL sit in a state project of its own, apart from the environment's resources project, so that no VM key, which reaches the resources project only, can reach the state; `bootstrap` SHALL claim each project by a marker in its description and refuse a project of the expected name that carries another. On Azure the state storage account SHALL sit in a state resource group of its own, apart from the environment's resource group, with shared-key access disabled so every access goes through an identity, and no host identity SHALL hold a role on it. `prod` is filled from the deploy answers by `init` or `init --deploy`; other environments copy it.

#### Scenario: Prod from the deploy answers

- **WHEN** the deploy layer has been rendered by `init` or `init --deploy`
- **THEN** `deploy/envs/prod.tfvars` is complete and `deploy --env prod` needs no edit to it

#### Scenario: Optional settings differ between environments

- **WHEN** `deploy/envs/staging.tfvars` sets `dags_paused_at_creation = true` and `root_volume_size_gb = 60`, and `deploy/envs/prod.tfvars` sets neither
- **THEN** staging's DAGs start paused on 60 GB root volumes, while prod's start unpaused on 30 GB volumes

#### Scenario: Host reads the state on Azure

- **WHEN** code on an Azure VM asks for the environment's Terraform state blob
- **THEN** Azure refuses the read

### Requirement: State bucket is created by bootstrap

`bootstrap` SHALL create the environment's state bucket before the first `terraform init`, because a bucket the module creates cannot hold the module's own state, and `destroy` SHALL leave it in place.

#### Scenario: Two environments

- **WHEN** `staging` and `prod` are both deployed
- **THEN** each has its own tfvars file and its own state in the cloud's object storage
- **AND** destroying one leaves the other untouched

#### Scenario: First deploy

- **WHEN** `deploy --env prod` runs for the first time
- **THEN** the state bucket exists before `terraform init` runs
- **AND** the artifacts and logs bucket is created by the apply

#### Scenario: Destroy keeps state

- **WHEN** `destroy --env prod` completes
- **THEN** the state bucket still exists and holds the final state

### Requirement: CI deploys over OIDC where the cloud offers it, applying only on dispatch

The rendered GitHub Actions workflows SHALL authenticate to the chosen cloud through OIDC with no long-lived keys where the cloud offers OIDC federation (AWS and Azure). On Azure the deploy and plan identities SHALL be user-assigned managed identities with GitHub federated credentials, needing no app registration and no tenant-level object, and no GitHub secret SHALL hold an Azure credential. Scaleway IAM offers none, so there `bootstrap` SHALL store scoped API keys as GitHub secrets: the deploy key as secrets of the GitHub environment, which GitHub hands only to jobs that declare it, and the plan key as repository secrets. Neither key SHALL hold IAM rights, both SHALL expire, a rerun of `bootstrap` SHALL rotate them, and a workflow SHALL hand a key only to the step that runs `vecten`. Pull requests and pushes to main SHALL run the plan only, under a read-only plan identity that reads no secret and writes nothing but the Terraform state lock, except as this requirement states for Azure, and SHALL plan the cloud root only; a Snowflake root is planned when the apply workflow is dispatched. On Azure Terraform's backend locks by leasing the state blob itself, so the plan identity's lease right SHALL be limited to the environment's state blobs and to listings under their key, and it can therefore also overwrite the state blob; the state account's blob versioning SHALL keep every earlier version recoverable. The Scaleway plan identity reads nothing outside the state, and the Azure plan identity cannot read Key Vault secret values, which Terraform reads to refresh a secret, so pull-request plans on both SHALL run without a refresh. The apply workflow, which applies and then ships each component, SHALL run only when dispatched, under the deploy identity, which trusts only jobs that declare the environment. Only the chosen cloud's workflows SHALL be rendered. Apply, deploy and ship runs SHALL share one concurrency group per environment, so two runs never apply or ship to the same environment at once.

#### Scenario: Pull request

- **WHEN** a pull request changes `deploy/`
- **THEN** the plan workflow runs under the plan identity and posts the plan of the cloud root, and nothing is applied

#### Scenario: Push to main

- **WHEN** a change is pushed or merged to main
- **THEN** the plan workflow runs and nothing is applied

#### Scenario: Dispatched deploy

- **WHEN** `vecten deploy --env prod` dispatches the apply workflow
- **THEN** the plan is applied and every component in `components` is shipped

#### Scenario: Two dispatches for one environment

- **WHEN** `vecten deploy --env prod` is dispatched while an earlier prod apply is still running
- **THEN** the second run waits for the first to finish and never runs Terraform at the same time

#### Scenario: Credentials in the repository

- **WHEN** the rendered workflows and secrets of an AWS or Azure project are inspected
- **THEN** no cloud access key, client secret or service account key is stored; trust is OIDC only

#### Scenario: Credentials in the repository on Scaleway

- **WHEN** the rendered workflows and secrets of a Scaleway project are inspected
- **THEN** the only cloud keys are the deploy key in the GitHub environment's secrets and the plan key in the repository's secrets, both expiring and neither holding IAM rights
- **AND** the plan job declares no environment, and each key reaches only the step that runs `vecten`

#### Scenario: Azure plan identity outside the state blob

- **WHEN** the Azure plan identity writes a blob in the state container other than its environment's state, or reads a Key Vault secret
- **THEN** Azure refuses the request

### Requirement: deploy refuses a commit that is not on main

`deploy --env <env>` run from a laptop SHALL refuse when the checked-out commit is not on the remote default branch, naming the branch, so production never runs code review did not see. Terraform backend locking SHALL be verified on each cloud before its release test.

#### Scenario: Deploy from a feature branch

- **WHEN** `deploy --env prod` runs on a commit not on `origin/main`
- **THEN** it exits non-zero and names the branch

### Requirement: Content ships on merge without Terraform

A rendered ship workflow SHALL run on every push to the default branch and ship the first environment of the promotion order, `prod` when none is declared, once that environment is deployed; it SHALL read the order from the pushed commit's `vecten.toml` when it runs, so changing the order needs no re-render. It SHALL run `vecten ship --env <env>`, which builds one content bundle, the DAGs, the dbt project, `osi/` and `evals/` at that commit, ships it to every component host through the cloud's `ship` mechanism, and runs no Terraform and creates nothing billable. The bundle SHALL record its commit, and every host SHALL keep the previous bundle to roll back to when the health poll fails.

#### Scenario: Merged metric fix reaches both hosts

- **WHEN** a pull request editing `osi/metrics.json` and a dbt mart merges to main in a project with no promotion order
- **THEN** the ship workflow places the bundle at that commit on `prod`'s platform host and MCP host without anyone dispatching `deploy`

#### Scenario: Merge with a promotion order

- **WHEN** `[deploy] promotion = ["dev", "prod"]` and a pull request merges to main
- **THEN** the ship workflow ships the merged commit to `dev`, and no `prod` host changes

#### Scenario: Ship before deploy

- **WHEN** a push to main happens before the first environment of the order has ever been deployed
- **THEN** the ship workflow exits without shipping and says the environment is not deployed

#### Scenario: Health poll fails after ship

- **WHEN** a shipped bundle leaves a component's URL unanswered or not healthy (Airflow: HTTP 200 with a healthy metadatabase; the MCP: HTTP 200 from `/health`)
- **THEN** the host restores the previous bundle and the workflow fails naming the component

#### Scenario: Agent fails after the swap

- **WHEN** the VM agent fails after it has pointed `current` at the new bundle
- **THEN** the agent itself restores the previous bundle and NGINX, and the workflow fails naming the step and the commit it rolled back to

#### Scenario: A container fails at startup

- **WHEN** the MCP container exits at startup and restarts in a loop, so `compose up` fails
- **THEN** `vecten ship` and the workflow print, after the failure, the last log lines of each failing container with its service name, every secret value the agent injected masked and the rest redacted, without anyone opening a session on the VM

#### Scenario: Compose fails before a container runs

- **WHEN** `docker compose up` fails on a host before any container is failing, as when an image cannot be pulled or built
- **THEN** `vecten ship` and the workflow print, after the failure, the last lines of compose's own output, masked and redacted the same way

### Requirement: The dbt DAG records the commit it built

The rendered dbt DAG SHALL run from the shipped bundle and, after a green build, SHALL write the bundle's commit as the environment's built commit to a location the MCP host may read, so the `mcp` component can tell which model matches the warehouse. On every cloud that location SHALL be `platform/dbt/built_commit` in the environment's bucket.

#### Scenario: Built commit advances

- **WHEN** the dbt DAG completes a green build from the bundle at commit `a3f9c2e`
- **THEN** the built commit for the environment reads `a3f9c2e`

#### Scenario: Red build

- **WHEN** the dbt DAG fails
- **THEN** the built commit is unchanged

### Requirement: Deploy facts are committed, run records are not

The CLI SHALL record non-secret deploy facts, whether an environment is bootstrapped, its last deployed commit and whether the first user was added, under `[environments.<env>]` in `vecten.toml`, so a second clone of the project sees the same `next`. Run records that only the laptop needs stay under `.vecten/`.

#### Scenario: Second clone

- **WHEN** a colleague clones a project whose `prod` is deployed and has users
- **THEN** `next` does not offer `bootstrap`, the deploy ask or the first-user ask again

### Requirement: Default read grants have one owner

When `mcp` is a component, the default group's reads on `core` and `marts` SHALL be owned by the `mcp` component's state database alone. The Snowflake module MUST NOT grant `analyst` `USAGE` or future `SELECT` on any schema, and the Postgres setup SQL that `ship` runs MUST NOT grant `analyst` `USAGE` or default privileges. On a deployment whose Terraform state holds the earlier `analyst` grant resources, the module SHALL drop them from state without revoking them.

#### Scenario: Snowflake deployment with the MCP upgraded

- **WHEN** `deploy` runs the upgraded module for an environment whose state holds `analyst_schema` and `analyst_future`
- **THEN** the plan revokes no grant from `ANALYST`, and the state no longer holds those resources

#### Scenario: Revoke survives a later deploy

- **WHEN** the default group's `marts` grant has been revoked through the MCP and `deploy --env prod` applies the Snowflake module again
- **THEN** `ANALYST` holds no `USAGE` and no future grant on `MARTS`

#### Scenario: Postgres ship with the MCP

- **WHEN** `ship` runs the setup SQL on a Postgres deployment with `mcp` in `components`
- **THEN** no statement grants `analyst` a privilege on `core` or `marts`

### Requirement: Platform-only deployments grant the default reads

When `mcp` is not a component, the Snowflake module and the Postgres setup SQL SHALL grant `analyst` `USAGE` and future `SELECT` on tables and views in `core` and `marts`, as before this change.

#### Scenario: Platform-only Snowflake deployment

- **WHEN** `deploy` runs for a Snowflake project without the `mcp` component
- **THEN** `ANALYST` holds `USAGE` and future `SELECT` on tables and views in `CORE` and `MARTS`

### Requirement: The dbt DAG records the relations it built

After a green build that leaves no node out, the rendered dbt DAG SHALL write the relations the dbt project's models, snapshots and seeds build, each with its database, schema, name and kind, together with the build's finish time, to `platform/dbt/built_relations.json` in the environment's bucket. The finish time SHALL be the one the DAG records as the time the build finished, so a later build, narrowed or red, that records another is seen to postdate it. A red or narrowed build SHALL leave the record as it was. The MCP host SHALL be allowed to read the record, as it reads the built commit.

#### Scenario: Green build

- **WHEN** the dbt DAG finishes a green build that leaves no node out
- **THEN** `platform/dbt/built_relations.json` lists every table, view and snapshot the build made, and its finish time equals `platform/dbt/build_finished_at`

#### Scenario: Narrowed build

- **WHEN** a manual run of the dbt DAG with `select` finishes
- **THEN** the record is unchanged, and `platform/dbt/build_finished_at` holds a later time than it

### Requirement: Host identities read no Parameter Store values

On AWS the permissions boundary every host role carries SHALL allow the actions the Systems Manager agent needs to receive and run commands, and SHALL NOT allow reading Parameter Store values, so code holding a host's identity cannot read parameters that belong to other workloads in the account.

#### Scenario: Unrelated parameter

- **WHEN** code on a VM asks Parameter Store for a parameter its environment did not create
- **THEN** the request is refused by the boundary

#### Scenario: Ship still reaches the VM

- **WHEN** CI ships a bundle to an AWS VM over Run Command
- **THEN** the VM's agent receives and runs the command

### Requirement: The MCP server's Postgres connections require TLS

Outside `up`, the MCP server SHALL require TLS on its connection to the state database and on its connections to a Postgres warehouse, and SHALL refuse to connect when the server offers no TLS.

#### Scenario: State database without TLS

- **WHEN** the deployed MCP server connects to a state database that offers no TLS
- **THEN** the connection is refused rather than made in plain text

#### Scenario: Local stack

- **WHEN** `up` starts the MCP server against the local Postgres container
- **THEN** the server connects without requiring TLS

### Requirement: A deployed bundle can take its base images from another registry

When the job that builds a host's bundle sets `VECTEN_IMAGE_REGISTRY`, as `vecten up` already honours it, the bundle's project layer SHALL build on the base images of that name and tag in that registry instead of the published ones, so a stack not yet released can be deployed and tested on a real cloud before it is merged. Without it the bundle SHALL build on the published images, as before.

#### Scenario: Bundle with an image registry override

- **WHEN** a ship runs in a job that sets `VECTEN_IMAGE_REGISTRY=example.azurecr.io`
- **THEN** each host's project layer starts `FROM example.azurecr.io/vecten-airflow:<version>` or `FROM example.azurecr.io/vecten-mcp:<version>`, the version the versions table pins

#### Scenario: Bundle without an override

- **WHEN** a ship runs in a job that does not set `VECTEN_IMAGE_REGISTRY`
- **THEN** each host's project layer builds on the published base images

#### Scenario: Generated workflows leave the override unset

- **WHEN** `vecten init` renders a project's workflows
- **THEN** no job sets `VECTEN_IMAGE_REGISTRY`; a pre-release check adds it to the ship job by hand, naming a registry that allows anonymous pulls, since the hosts pull without signing in

### Requirement: Azure resources carry the environment's tags

Every resource that accepts tags, of those `bootstrap` and the Terraform module declare on Azure, SHALL carry the tags `vecten:project` and `vecten:env` with the project's and the environment's names, so leftovers, soft-deleted vaults among them, are found by tag. Private DNS zones and their network links SHALL carry none, because Azure drops tag names holding a colon on them, which would leave every plan unclean; they sit in the environment's tagged resource group.

#### Scenario: Leftovers found by tag

- **WHEN** an environment is destroyed and the subscription's resources are listed by the `vecten:project` and `vecten:env` tags
- **THEN** every resource the environment still holds is found, either by its own tags or through its tagged resource group, and so is every vault it left soft-deleted

#### Scenario: Clean plan after apply

- **WHEN** `deploy --env prod` runs a second time on Azure with nothing changed
- **THEN** the plan proposes no change, including no tag change on the private DNS zone or its link

### Requirement: Azure bounds what the deploy identity can grant

On Azure the deploy identity's Role Based Access Control Administrator assignment on the environment's group SHALL be conditioned to the four data roles hosts need (two Key Vault secret roles, Storage Blob Data Reader, bootstrap's blob writer role) for service principals, so CI cannot grant control or remove its own Contributor or that assignment. Bootstrap writes the condition before the host identities exist; the runbook SHALL say those roles can go to any service principal of the tenant.

#### Scenario: Host role assigned

- **WHEN** the apply workflow's Terraform assigns Key Vault Secrets User on a scope's vault to a host's identity
- **THEN** the assignment is created

#### Scenario: Wider role refused

- **WHEN** the deploy identity tries to assign Owner, Contributor, Key Vault Administrator, Storage Blob Data Owner, Storage Blob Data Contributor or Role Based Access Control Administrator, to assign one of the four roles to a user or a group, or to assign one outside the environment's group
- **THEN** Azure refuses the assignment

#### Scenario: Own boundary

- **WHEN** the deploy identity tries to delete its own Contributor or Role Based Access Control Administrator assignment
- **THEN** Azure refuses the deletion

### Requirement: Authenticate deployed PostgreSQL servers

Each client connecting to deployed PostgreSQL SHALL verify the server certificate before authentication. AWS RDS and Azure SHALL use hostname and certificate-chain verification. Scaleway managed databases SHALL use their own instance CA. A laptop stack SHALL continue to work with its local PostgreSQL container.

#### Scenario: Upgrade an existing environment

- **WHEN** a project with 0.2.0 Terraform outputs ships the updated stack
- **THEN** the release carries the CA for each managed instance and the setup and runtime clients reconnect using that CA without replacing the database

#### Scenario: Certificate is untrusted

- **WHEN** a deployed connection for setup, backup, administration, Airflow, MCP, dlt or dbt receives an untrusted certificate
- **THEN** the connection fails without retrying in a weaker TLS mode

#### Scenario: Administrator connects through AWS port forwarding

- **WHEN** an administrator connects to RDS through the tunnel on their laptop
- **THEN** the client connects to the loopback address and verifies the certificate against the original RDS endpoint name

### Requirement: A lost lock race runs again

A Terraform command that fails because it lost a lock race in which it held no lock and changed
nothing SHALL run again, up to three times, five seconds apart. The races are the S3 lock object
gone again before Terraform reads its holder; on Azure, `init` of a state blob that does
not exist yet, which takes its lease once without Terraform's lock wait; and, on Azure, a state
blob whose lease is held but whose lock ID its holder has not written yet, which the lock wait
cannot read. A lock still held after the lock wait SHALL fail at once.

#### Scenario: A deploy straight after a push on Azure

- **WHEN** `vecten deploy` applies while the push's plan holds the state blob's lease and has not
  written its lock ID yet
- **THEN** the apply runs again and the deploy continues

#### Scenario: A first deploy races the push's plan on Azure

- **WHEN** `vecten deploy` initialises a new environment's cloud root while the plan the push
  started holds the lease that writes the empty state
- **THEN** the deploy's `init` runs again and the deploy continues once the plan has written it

### Requirement: One Scaleway database instance per name

vecten finds a Scaleway database instance by the name the module gives it. When the project
holds several instances of that name, deploy, ship and destroy SHALL refuse with exit 4, naming
each instance's ID and status, and `destroy` SHALL refuse before taking any final snapshot. The
runbook SHALL say how to find the instance Terraform's state holds and delete the others.

#### Scenario: A retried create left a duplicate

- **WHEN** the project holds two instances named `<prefix>-warehouse`, one `ready` and one
  `provisioning`, and `vecten destroy --env prod --confirm prod` runs
- **THEN** it exits 4 naming both IDs and statuses, takes no snapshot and destroys nothing

### Requirement: Terraform failures show their error

A failed Terraform step SHALL report the last lines of Terraform's error output, without any
line that may hold a secret: a password, secret, token, credential, private key, `key =` value
or credentials in a URL. When it withholds lines, the message SHALL say how many.

#### Scenario: A destroy blocked by a private network

- **WHEN** `terraform destroy` fails because a private network still has attached resources
- **THEN** `vecten destroy` prints Terraform's error lines naming the private network

### Requirement: The setup host waits for a new master grant

Terraform grants the setup host a managed database's master secret once the instance exists, and
the cloud may apply the grant some time later. When the setup host is refused a master secret it
needs, the agent SHALL read it again every ten seconds for up to two minutes before the ship
fails, naming the secret.

#### Scenario: The first ship of a new environment

- **WHEN** the first ship runs while the host role's new grant on the state instance's master
  secret has not taken effect
- **THEN** the setup waits, reads the secret once the grant applies, and the ship succeeds

### Requirement: A refused warehouse certificate is named

When the MCP cannot log in to a PostgreSQL warehouse because the server's certificate was refused,
its startup error SHALL say why, without naming the host: a certificate that does not name the
host points at `host` under `[warehouse]`; a certificate no trusted CA signed points at
`deploy/warehouse-ca.pem`, or for a managed instance at shipping again for its current CA. Only
`verify-full` checks the name, so a failure under `verify-ca`, as on Scaleway, is never reported
as a name mismatch.

#### Scenario: A host that is not on the certificate

- **WHEN** `[warehouse] host` is an address the self-managed warehouse's certificate does not name
- **THEN** the MCP stops with an error that says its server certificate does not name the host
  and points at `host` under `[warehouse]`, and the ship rolls back

### Requirement: Root volume size per environment

Every VM's root volume SHALL be sized by `root_volume_size_gb` in the environment's tfvars: GiB on AWS, where the volume is an encrypted gp3 volume, GB on Azure, where it is the VM's Standard SSD OS disk, and GB on Scaleway. The setting SHALL be optional, with a default of 30. Every cloud module SHALL refuse a value below 30 or one that is not a whole number, because no EBS, Azure managed disk or SBS volume shrinks. The AWS module SHALL also refuse a value above 16384, the gp3 maximum. The thin root SHALL pass the tfvars value to the module, and a missing value SHALL leave the module's default.

#### Scenario: Default

- **WHEN** an environment whose tfvars do not set `root_volume_size_gb` is deployed
- **THEN** every VM's root volume is 30 GB

#### Scenario: Larger volume

- **WHEN** `deploy/envs/prod.tfvars` sets `root_volume_size_gb = 80` and `deploy --env prod` runs on AWS
- **THEN** the plan sets every host's root volume to 80 GiB, still encrypted gp3

#### Scenario: Too small

- **WHEN** the tfvars set `root_volume_size_gb = 20`
- **THEN** the plan fails on the variable's validation and nothing is applied

### Requirement: The platform host reaches dbt package sources

The host that runs the dbt DAG SHALL be able to open outbound HTTPS connections to dbt hub (`hub.getdbt.com`) and GitHub (`github.com` and `codeload.github.com`), and its image SHALL carry `git`, because the DAG's `deps` task installs the project's own packages from `dbt/project-packages.yml` on every run, into a scratch directory a ship empties. Both clouds' modules already allow every outbound connection from the hosts; a change that narrows egress SHALL keep these destinations.

#### Scenario: Hub and git packages on the host

- **WHEN** `dbt/project-packages.yml` lists a pinned hub package and a pinned public git package and the dbt DAG runs on a deployed host
- **THEN** its `deps` task installs both, and `build` uses them

### Requirement: Service hostnames reach DNS through deploy and certificates through ship

`vecten deploy`, including `--plan-only`, SHALL pass the cloud root the variable `service_hostnames`, a map from each hostname label bound in `vecten.toml` to the `host` component of its service, and SHALL pass nothing when no hostname is bound. The scaffolded thin root SHALL declare the variable with an empty default and pass it to the module. When a hostname is bound and the root does not declare the variable, `deploy` SHALL refuse before Terraform runs, naming `vecten update`. Each cloud module SHALL validate the map (label shape, reserved labels, `@` refused where the domain equals the DNS zone, components among `components`), SHALL create one A record per label, `<label>.<domain>` or the domain itself for `@`, pointing at the host that serves the component, beside the built-in records, and SHALL list the names each host serves in the output field `hosts[<host>].service_hostnames`, identically on both clouds. `ship` SHALL append a host's `service_hostnames` to `host.json`'s `hostnames`, so the VM agent issues and the renewal timer renews their certificates as it does for the built-in names. A bound hostname absent from the outputs SHALL NOT be passed to the agent or rendered in NGINX; `ship` SHALL report its routes as waiting for `vecten deploy --env <env>`, and `next` SHALL offer that command.

#### Scenario: Portal hostname on AWS

- **WHEN** a project binds `hostname = "portal"` for a service on `platform` and `vecten deploy --env prod` runs on AWS under `standard`
- **THEN** Route 53 holds `portal.<domain>` pointing at the platform VM's Elastic IP, and the outputs list it under the platform host's `service_hostnames`

#### Scenario: Same hostname on Scaleway under minimal

- **WHEN** the same project deploys on Scaleway with `profile = "minimal"`
- **THEN** Domains and DNS holds `portal.<domain>` pointing at the one VM's flexible IP

#### Scenario: Certificate on the next ship

- **WHEN** `ship --env prod` runs after that deploy
- **THEN** the VM holds a Let's Encrypt certificate for `portal.<domain>` and serves the portal's routes over HTTPS

#### Scenario: Route added before its deploy

- **WHEN** a merge binds a new hostname `bot` and the ship workflow runs before `vecten deploy --env prod`
- **THEN** the ship succeeds, the service runs, its routes are not served, the ship's output reports them as waiting for `vecten deploy --env prod`, and `next` offers that command

#### Scenario: Project without services

- **WHEN** a project binds no hostname and `vecten deploy --env prod` runs
- **THEN** the plan holds no change caused by this requirement, and `host.json` lists only the built-in hostnames

### Requirement: The VM agent isolates services and hands them their secrets

The VM agent SHALL enforce the cloud metadata drop rule for every generated service
bridge before services start on ship and before Docker starts at boot. It SHALL continue to accept
earlier host records that specify one exact bridge name or have no service network. An agent that cannot install the
rule SHALL fail the isolation step. The host record's `service_secrets` list SHALL retain
its empty default. The agent SHALL read the permitted secrets from their declared scopes,
pass them to Compose through the environment and mask them in ship output. The agent SHALL
use the Python 3.9 standard library and its Terraform copy SHALL be byte-identical.

#### Scenario: New and previous bridges during an upgrade

- **WHEN** a bundle specifies the service bridge prefix
- **THEN** the guard installs a rule covering new service bridges and the previous shared bridge
- **AND** the default stack bridge stays outside the rule

#### Scenario: Ship with a bot on AWS

- **WHEN** a bundle binding `acme-bot`'s service, whose manifest declares `ACME_BOT_TOKEN`, is shipped to an AWS platform VM
- **THEN** the drop rule covering the service's bridge exists before the service starts, and the service's environment holds `ACME_BOT_TOKEN` read from the `platform` scope

#### Scenario: Reboot

- **WHEN** the VM reboots
- **THEN** the rule is in place before Docker restarts any service, and the agent's boot step ensures it again before it starts the stack

#### Scenario: Rule cannot be installed

- **WHEN** the agent's iptables command fails on a host with a bound service
- **THEN** a ship fails naming the isolation step before the swap, and the running release keeps serving
- **AND** at boot the agent stops the service containers and leaves the rest of the stack running

#### Scenario: Rollback to a bundle without services

- **WHEN** the agent restores a release whose host record has no service network
- **THEN** it starts that release without error and installs no rule

### Requirement: Ship reports services without rolling back for them

After the component polls, `ship` SHALL poll `https://<hostname>/_vecten/health` for each served service hostname that has a health path, and SHALL report each bound service as `healthy`, `unhealthy`, `waiting for deploy`, `not routed` (no hostname bound) or `served` (its hostname is served and it declares a health command, which only Compose runs), in its output and with `--json`. A service's state SHALL NOT fail the ship or restore the previous bundle. `ship` SHALL also report named volumes of services no longer bound on the host.

#### Scenario: Unhealthy portal

- **WHEN** a shipped bundle's portal answers 500 on its health path while Airflow and the MCP pass their polls
- **THEN** `ship` exits 0, the bundle stays, and the output reports the portal as `unhealthy`

### Requirement: Promotion order

`[deploy] promotion` in `vecten.toml` SHALL declare the order in which code reaches environments, as a list of at least two environment names, without repeats, each with its own `deploy/envs/<env>.tfvars`, and with `prod` as the last name. A chain of any length SHALL be accepted, such as `["dev", "prod"]` or `["dev", "staging", "prod"]`; each environment after the first promotes from the one before it. Without the key the order SHALL be `["prod"]`. A push to the default branch ships the first environment of the order; each later environment ships only by promotion; an environment outside the order ships only when dispatched, as it does today. The CLI SHALL refuse to write the key while the project's workflows were rendered by an earlier release, naming `vecten update`.

#### Scenario: No order declared

- **WHEN** `vecten.toml` declares no `[deploy] promotion`
- **THEN** a push to the default branch ships `prod`, as it did before the key existed

#### Scenario: Invalid order

- **WHEN** `[deploy] promotion = ["dev", "staging"]` names no `prod`, `["prod", "staging"]` puts `prod` before another environment, or the list names an environment without a tfvars file
- **THEN** every command reading `vecten.toml` exits non-zero naming the key and the problem

#### Scenario: Three environments

- **WHEN** `[deploy] promotion = ["dev", "staging", "prod"]` and a change is merged
- **THEN** the push ships `dev`, `vecten promote --env staging` ships the commit `dev` shipped, and `vecten promote --env prod` ships the commit `staging` shipped

#### Scenario: Workflows older than the order

- **WHEN** a person records an order in a project whose `[project] scaffold_version` predates promotion
- **THEN** the command exits non-zero naming `vecten update`, and `vecten.toml` is unchanged

### Requirement: A later environment ships only a commit the environment before it shipped

The apply and ship workflows SHALL take a `commit` input beside `environment`, run on the default branch, and check out that commit. Inside GitHub Actions, before any Terraform or ship, the CLI SHALL refuse a commit that is not an ancestor of the remote default branch, and, for an environment after the first in the order, a commit whose `vecten/ship/<previous env>` status is not `success`, naming the commit and the environment. A promoted run SHALL build its bundle and read the environment's tfvars and Terraform roots from the promoted commit, and SHALL install the `vecten` version the promoted commit's `[project] scaffold_version` names. Every ship and deploy inside GitHub Actions SHALL fetch the remote default branch and read the promotion order and the facts under `[environments.<env>]` from its head, not from the commit the run checked out, which a re-run or a dispatch on another ref can make an older or an unreviewed one.

#### Scenario: Promotion of what dev shipped

- **WHEN** `[deploy] promotion = ["dev", "prod"]`, commit `a3f9c2e` shipped to `dev` with status `success`, and the ship workflow is dispatched for `prod` with `commit: a3f9c2e`
- **THEN** the bundle at `a3f9c2e` is on every `prod` host, built by the `vecten` version `a3f9c2e` pins

#### Scenario: Commit dev never shipped

- **WHEN** the ship workflow is dispatched for `prod` with a commit whose `vecten/ship/dev` status is missing or `failure`
- **THEN** the run exits non-zero naming the commit and `dev`, and no host changes

#### Scenario: Commit off the default branch

- **WHEN** the ship workflow is dispatched with a commit that only a feature branch holds
- **THEN** the run exits non-zero naming the commit and the default branch, and no host changes

#### Scenario: Re-run of a ship from before the order

- **WHEN** commit `9c01d2e` was pushed and shipped to `prod` before `[deploy] promotion = ["dev", "prod"]` was adopted on the default branch, and its ship run is re-run, so the run checks out `9c01d2e`, whose `vecten.toml` declares no order
- **THEN** the run reads the order from the default branch's head, exits non-zero naming `9c01d2e` and `vecten/ship/dev`, and no host changes, provided `9c01d2e` pins a `vecten` release that reads the order from the head

#### Scenario: Dispatch on a branch without the order

- **WHEN** the default branch declares `[deploy] promotion = ["dev", "prod"]` and the ship or apply workflow is dispatched for `prod` on a branch whose `vecten.toml` declares no order, without a commit
- **THEN** the run exits non-zero naming the checked-out commit and the default branch, and no host or Terraform changes

#### Scenario: Dispatch on a branch for the first environment

- **WHEN** the ship workflow is dispatched for the first environment of the order, or for an environment outside it, on a feature branch, without a commit
- **THEN** the run exits non-zero naming the checked-out commit and the default branch, and no host changes

#### Scenario: Facts recorded after the promoted commit

- **WHEN** `prod` was first deployed after commit `a3f9c2e` was made, so `a3f9c2e`'s `vecten.toml` records no deploy for `prod`, and `a3f9c2e` is promoted to `prod`
- **THEN** the run reads `prod`'s facts from the default branch's head and ships

### Requirement: Every ship records its outcome on the commit

Every ship that runs in GitHub Actions SHALL set the commit status `vecten/ship/<env>` on the commit it ships: `pending` when it starts, `success` once every host it ships answers its health poll, and `failure` otherwise. A ship of a commit whose `vecten/ship/<env>` is already `success` SHALL leave that status, and the time it was set, as it is until the ship succeeds, and SHALL then set `success` again; a ship that cannot read the commit's status SHALL stop before any host changes when a later environment promotes from `<env>`. Among the default branch's last 200 commits, the one whose `vecten/ship/<env>` `success` status was set last SHALL be what that environment shipped last, so a promotion of an older commit with `--commit` makes that older commit what the environment runs.

#### Scenario: Ship succeeds

- **WHEN** the ship workflow ships commit `a3f9c2e` to `dev` and both hosts answer
- **THEN** `a3f9c2e` carries `vecten/ship/dev` with state `success`

#### Scenario: Ship rolls back

- **WHEN** a ship of `b71d004` to `dev` fails its health poll and the hosts restore `a3f9c2e`
- **THEN** `b71d004` carries `vecten/ship/dev` with state `failure`, and `a3f9c2e` is what `dev` shipped last

#### Scenario: Retry of the commit the environment runs fails

- **WHEN** `dev` shipped `a3f9c2e` and then `b71d004`, and a second ship of `b71d004` to `dev` fails, before any host changed or after the hosts restored their previous bundle
- **THEN** `b71d004` keeps its earlier `vecten/ship/dev` `success`, `b71d004` is what `dev` shipped last, and `vecten promote --env prod` ships `b71d004`

#### Scenario: Retry of a commit the environment left fails

- **WHEN** `staging` shipped `b71d004`, then `vecten promote --env staging --commit a3f9c2e` shipped the older `a3f9c2e`, and a later ship of `b71d004` to `staging` fails, before or after its hosts changed
- **THEN** `b71d004` keeps its earlier `success`, which is older than `a3f9c2e`'s, so `a3f9c2e` is still what `staging` shipped last

#### Scenario: Rollback by commit

- **WHEN** `staging` shipped `b71d004` and then `vecten promote --env staging --commit a3f9c2e` shipped the older `a3f9c2e`
- **THEN** `a3f9c2e` is what `staging` shipped last, and `vecten promote --env prod` ships `a3f9c2e`

### Requirement: Warn before removing a host with bound service volumes

Deploy SHALL identify bound services with named Docker volumes on each host the saved cloud plan deletes or replaces. It SHALL name the host and the volumes in the plan report and before applying, including when a profile change removes the old host. Creates and in-place updates SHALL produce no volume-loss warning.

#### Scenario: Replace a shared host

- **WHEN** the saved plan replaces the minimal profile's main host and services on either component declare volumes
- **THEN** the operator sees those volumes in the plan text and deploy warnings before Terraform applies the plan

#### Scenario: Replace only one component host

- **WHEN** the plan replaces the platform host and updates the MCP host in place
- **THEN** the warning lists only the platform host's bound service volumes
