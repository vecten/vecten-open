## ADDED Requirements

### Requirement: One Google Cloud project per environment

On Google Cloud an environment SHALL have a project of its own, which the operator creates, links to billing and names as `gcp_project` in the environment's tfvars; vecten SHALL create no project. `bootstrap` SHALL label the project `vecten_project` and `vecten_env`, and before any write it SHALL refuse with exit 4 a project whose labels name another Vecten project or environment, or that another environment's tfvars name. The labels are read through the Cloud Resource Manager API; where that is off, `bootstrap` SHALL change nothing and exit 3 with the command that turns it on, because it cannot yet tell whose project it is. Every resource that accepts labels, of those `bootstrap` and the Terraform module declare, SHALL carry the same two labels. Service accounts and DNS records accept none; the names of the service accounts SHALL begin with `vecten-`.

#### Scenario: Project already in use

- **WHEN** `bootstrap --env staging` runs and `gcp_project` names the project that holds `prod`
- **THEN** the command exits 4 naming `prod`, and nothing is written

#### Scenario: Labels not readable

- **WHEN** `bootstrap --env staging` runs and the Cloud Resource Manager API is off in the project
- **THEN** the command exits 3 with the command that enables the API, and nothing is written

#### Scenario: Leftovers found by label

- **WHEN** the project's resources are listed after a `destroy` by the two labels and the `vecten-` account names
- **THEN** only what `bootstrap` made, what `destroy` kept and the retained database backups are found

### Requirement: Google Cloud bounds the deploy identity

On Google Cloud the deploy identity SHALL hold roles on its environment's project only, and one custom role on the DNS zone. It SHALL hold no role that sets the project's IAM policy or a service account's policy, creates a service account or its key, changes a role, or enables an API. It SHALL act as the environment's host accounts and as no other account, the project's default Compute Engine account included. `bootstrap`, under the operator's login, SHALL create the host and runtime accounts of the hosts that the components and profile require, with every binding on the project and on those accounts, and SHALL record the hosts it prepared. When the configuration needs a host that is not recorded, `deploy` SHALL refuse with exit 3 before Terraform runs, naming `vecten bootstrap`.

The DNS role SHALL allow reading the zone and changing records, and SHALL NOT allow setting the zone's policy, because an identity that sets the policy can remove its own limit. Its binding SHALL sit on the zone, with a condition that admits `A` records at the environment's domain and under it. A change of domain or zone SHALL keep the previous place until the environment's Terraform state holds no record there, as on AWS.

#### Scenario: Grant refused

- **WHEN** the deploy identity grants Owner, or any other role, on the project
- **THEN** Google refuses the request

#### Scenario: Host account's policy

- **WHEN** the deploy identity sets the policy of a service account, or creates a key for one
- **THEN** Google refuses the request

#### Scenario: Default Compute Engine account

- **WHEN** the deploy identity starts a VM that runs as the project's default Compute Engine account
- **THEN** Google refuses, and no VM exists afterwards

#### Scenario: Another project

- **WHEN** the deploy identity reads a resource in another environment's project
- **THEN** Google refuses the request

#### Scenario: Record outside the domain on Google Cloud

- **WHEN** the deploy identity writes an `A` record beside its environment's domain, or one whose name only ends in the domain's text, or a `TXT` record under the domain
- **THEN** Google refuses the change

#### Scenario: The zone's own policy

- **WHEN** the deploy identity sets the DNS zone's IAM policy or deletes the zone
- **THEN** Google refuses the request

#### Scenario: Host added after bootstrap

- **WHEN** the profile changes from `minimal` to `standard` and `deploy --env prod` runs before `bootstrap`
- **THEN** the command exits 3 naming `vecten bootstrap --env prod`, and Terraform does not run

### Requirement: Containers on Google Cloud run under a runtime identity

On Google Cloud each host SHALL have two service accounts. The host account is attached to the VM and SHALL be used only by the root-owned agent: it reads the host's bundles, writes the host's ship status, reads the `setup` scope on the setup host, and mints tokens for the runtime account. The runtime account SHALL hold what the host's components need, and no right to the `setup` scope. No key SHALL exist for either.

A root-owned service on the host SHALL serve the runtime account's tokens in the metadata server's protocol, and containers SHALL find it through `GCE_METADATA_HOST`. It SHALL answer only requests that carry the `Metadata-Flavor: Google` header, SHALL never return a token of the host account, and SHALL renew a token before it expires. The agent SHALL drop all traffic from every container bridge to the metadata address `169.254.169.254` except DNS on TCP and UDP port 53, and SHALL refuse the token service's port from every bridge other than those of Airflow and the MCP. Both rules SHALL be in place before any container starts, on ship and at boot; when a rule cannot be installed, the agent SHALL start no container and fail. No vecten container SHALL use the host's network on Google Cloud, because that traffic does not pass the bridge rules.

#### Scenario: Airflow signs as the runtime account

- **WHEN** a task in the Airflow container uses Google's default credentials
- **THEN** it acts as the platform host's runtime account, and a read of the `setup` scope is refused

#### Scenario: Metadata server from a container

- **WHEN** a container on any bridge asks the metadata address for a token on port 80, 443 or 8080
- **THEN** it gets no answer, and the container still resolves names

#### Scenario: Token service from another bridge

- **WHEN** an extension service's container, or an image build, asks the token service for a token
- **THEN** the connection is refused

#### Scenario: Host account through the token service

- **WHEN** a container asks the token service for the host account's token by name
- **THEN** the service refuses the request

#### Scenario: Reboot on Google Cloud

- **WHEN** the VM restarts
- **THEN** both rules are in place before the first container starts

### Requirement: A retired Google Cloud project can be used again

`destroy` SHALL leave what `bootstrap` made in the project. The runbook SHALL hold the steps that retire a project, in this order: remove every binding of the environment's service accounts, on the project and on the DNS zone, then delete the accounts, then delete the identity pool, the state bucket and the project's labels. Google keeps a deleted identity pool, its provider and a deleted custom role under their names, so `bootstrap` SHALL restore a deleted one of the name it needs instead of creating it. It SHALL set a restored provider's repository condition before it lets any repository act as an account. Before it creates an account, it SHALL remove any policy entry left for a deleted account of the same name.

#### Scenario: Bootstrap after a retirement

- **WHEN** a retired project is bootstrapped for another repository
- **THEN** the pool is restored, the new repository can sign in, and the previous repository is refused

#### Scenario: Binding left behind

- **WHEN** the project's policy still holds an entry for a deleted account named `vecten-deploy`, and `bootstrap` runs
- **THEN** the entry is removed before the account is created, so the new account does not receive the old access

## MODIFIED Requirements

### Requirement: Supported clouds

A cloud outside `aws`, `scaleway`, `azure` and `gcp` SHALL be refused by name before any Terraform runs.

#### Scenario: Unsupported cloud

- **WHEN** `vecten.toml` names a cloud outside the three
- **THEN** the deploy exits with an error listing the supported clouds before any Terraform runs

### Requirement: Provider interface

Every provider SHALL offer the same eight operations: `bootstrap` an environment for CI, `provision` an environment and return its outputs, `destroy` it, `put_secret`, `get_secret`, `connection(env, db)` for `db` one of `warehouse`, `airflow` and `mcp_state`, `log_target` for an environment, and `ship(env, component, project_dir)` to place the content bundle on the component's host and start its profile. Providers SHALL exist for `aws`, `scaleway`, `azure`, `gcp` and `local`.

#### Scenario: Contract across providers

- **WHEN** the provider contract tests run
- **THEN** all four providers pass the same test set with their cloud SDKs mocked

#### Scenario: Connection per database

- **WHEN** `connection` is asked for `airflow` and for `mcp_state` in the same environment
- **THEN** both point at the environment's `state` instance
- **AND** each names its own database and its own role

### Requirement: Ship reaches the VM without SSH open to the internet

`ship(env, component, project_dir)` SHALL place the content bundle on the component's VM, build the project image layer there, run the in-database setup script when the component owns a database, and start that component's profile, without opening SSH to the internet: AWS through SSM Run Command; Azure through a managed Run Command on the VM; Scaleway and Google Cloud, which offer no run-command API, by a pull. On Azure the bundle SHALL be uploaded under `bundles/<host>/` in the environment's container, the command SHALL fetch it and run the same VM agent as on AWS, and the command's output and error SHALL be written as blobs by the host's identity under the host's first component's prefix, so the CLI reads the agent's whole output rather than the 4 KB Azure returns inline. Azure runs several commands on one VM at once, and listing a VM's commands before creating one leaves a gap two callers share, so a ship or a final dump SHALL first claim the host atomically: an exclusive lease on `locks/<host>` in the environment's container, a path no host identity reaches, naming its holder and held from before the bundle upload or the dump through the health poll and any rollback. The lease SHALL be renewed while held and lapse within a minute of a holder that dies, so a claim recovers on its own; a caller that finds the host claimed SHALL wait within the window and then exit non-zero naming the holder, having changed nothing on the host, and a holder whose lease lapsed SHALL exit non-zero saying another run may have started. A ship whose health poll fails SHALL confirm it still holds the claim before it rolls back, rolling back nothing otherwise, and the rollback SHALL change the host only while the host still runs the release this ship made: each ship SHALL record a unique invocation on the host once its release is current, and a later ship of the same commit records its own. A ship's unpacking of its release, its release change and that record, and a rollback's check of it and its change of the release, SHALL run under one lock local to the VM, so neither interleaves with the other and no ship's cleanup removes a release another ship has unpacked but not yet made current. Each Run Command SHALL carry a name of its own, so two callers never share its output blobs. Before it starts a Run Command the CLI SHALL also wait, within the window, for any earlier vecten Run Command still running on the host, as one a cancelled run left behind. On Scaleway and Google Cloud CI SHALL upload the bundle under `bundles/<host>/` in the environment's bucket and rewrite that host's pointer object to name its commit; a watcher that the VM's user data installs SHALL pull the bundle the pointer names, ship it with the same VM agent as on AWS, and write a status object with the outcome, under the host's first component's prefix on Scaleway and under `ship-status/<host>/` on Google Cloud, where only the host account and the deploy identity SHALL write, which CI waits for, bounded by a window, before it polls the component's URL.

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

#### Scenario: Ship mcp on Google Cloud

- **WHEN** `vecten ship --env prod` runs for a Google Cloud project with the `mcp` component
- **THEN** CI uploads the bundle and rewrites the host's pointer, the watcher on the VM ships it with the host account's identity and writes the status, and no port other than 80 and 443 is open

#### Scenario: Status of an earlier ship on Google Cloud

- **WHEN** a commit is shipped a second time and the status of its first ship is still in the bucket
- **THEN** the CLI ignores that status and waits for the one that answers this ship's request

### Requirement: Environment shape

Every environment SHALL have: the Postgres instances the profile requires; one VM per host with its own cloud identity, which on Google Cloud is a pair of service accounts; a secrets store and the identities GitHub Actions deploys and plans with, both created by `bootstrap`, which are an OIDC trust on AWS, user-assigned managed identities with GitHub federated credentials on Azure, service accounts reached through a workload identity pool on Google Cloud and, on Scaleway, whose IAM offers no OIDC federation, scoped API keys stored as GitHub secrets; an object storage bucket with a prefix per component, which on Azure is one Blob container in a storage account of the environment; DNS records for both built-in hostnames and for each bound service hostname, with TLS on each VM for the names it serves; and one network with inbound 80 and 443 only.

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

### Requirement: Managed Postgres names the impersonated person in its log

When `mcp` is a component and the warehouse is Postgres, the setup script SHALL create the `impersonator` login role with its credential at `mcp/impersonator` beside the `provisioner`. On AWS, Azure and Google Cloud the `warehouse` instance SHALL be configured with a `log_line_prefix` that includes `%u` and `%a`, so every log line carries the session user and the application name. Scaleway's Managed Databases accept no `log_line_prefix`, so on Scaleway the instance SHALL keep the engine's settings, and the person SHALL be named by `application_name` in `pg_stat_activity` and by the MCP audit.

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

Each VM SHALL run under its own cloud identity. Every secret SHALL have an environment-variable-style name whose prefix picks its scope: `MCP_*` the `mcp` scope, `DEPLOY_*` the `deploy` scope, `ADMIN_*` the `admin` scope, `SETUP_*` the `setup` scope and any other name the `platform` scope, stored in the cloud secrets store as `vecten/<project>/<env>/<scope>/<NAME>`; on Scaleway that is the secret `<NAME>` at the path `/vecten/<project>/<env>/<scope>`; on Azure, which grants read per vault rather than per name prefix, each scope SHALL have a Key Vault of its own, `<prefix>-<scope>`, holding `<NAME>` with every `_` replaced by `-`, which is reversible because a secret name holds no `-`; Key Vault compares names without regard to case, so on Azure a name holding a lower-case letter or longer than 127 characters SHALL be refused naming the rule; on Google Cloud, whose secret names hold no `/`, that is the secret `vecten-<project>-<env>-<scope>-<NAME>`. The `setup` scope holds the database instances' admin credentials where the cloud does not manage them (Scaleway, Azure and Google Cloud), and only the setup host reads it. The credentials this spec calls `mcp/provisioner` and `mcp/impersonator` are `MCP_PROVISIONER_PASSWORD` and `MCP_IMPERSONATOR_PASSWORD` in the `mcp` scope. The platform VM's identity SHALL read secrets in the `platform` scope only and write only the `platform/` bucket prefix; the MCP VM's identity SHALL read the `mcp` scope only, write only the `mcp/` prefix, and read the dbt DAG's build records `platform/dbt/built_commit`, `platform/dbt/build_finished_at` and `platform/dbt/built_relations.json`, and nothing else under `platform/`. On Azure each prefix rule SHALL be a role assignment on the environment's container with a condition on the blob path and on the prefix a listing request names, so a host lists only inside its own prefix; a host writes through a role `bootstrap` defines that holds blob data actions only, because Storage Blob Data Contributor also lets its holder delete the container, which no condition limits. On Google Cloud each scope SHALL be a role binding with a condition on the secret's name prefix, and each bucket rule a binding on the environment's bucket with a condition on the object's name and, for a listing, on the prefix the request names, both ending in a slash; the MCP VM's three build records SHALL be named one by one. These rights belong to the VM's runtime account, except where "Containers on Google Cloud run under a runtime identity" gives them to the host account. Under `minimal` the one VM SHALL hold both. No VM SHALL read the `deploy` or `admin` scope; the CI deploy identity reads and writes every scope. The setup host SHALL also create, write and read back exactly the generated credentials named in "Databases are private and set up from the VM". Bundles SHALL be written only by CI. A contract test SHALL assert the boundary on every provider.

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

#### Scenario: Secret name on Google Cloud

- **WHEN** `vecten secret set HUBSPOT_API_KEY --env prod` runs for project `acme` on Google Cloud
- **THEN** the value is stored as a version of `vecten-acme-prod-platform-HUBSPOT_API_KEY`, and `vecten secret list --env prod` prints `HUBSPOT_API_KEY`

#### Scenario: MCP VM reads past the build records on Google Cloud

- **WHEN** code on a Google Cloud MCP VM reads the three build records, and then a run's results under `platform/dbt/runs/`
- **THEN** the three reads succeed and the last is refused by Google

#### Scenario: Listing outside the host's prefix on Google Cloud

- **WHEN** code on a Google Cloud platform VM lists the environment's bucket with no prefix, with `platform` without the slash, or with `mcp/`
- **THEN** Google refuses the listing

### Requirement: Databases are private and set up from the VM

No managed Postgres instance SHALL be reachable from the internet, unless `database_public_cidrs` in tfvars opts in, and then only from the address ranges it lists. On Azure an instance SHALL be created in public-access mode with public network access disabled and reached through a private endpoint in the environment's network, because Azure fixes a server's network mode at creation and a server joined to a subnet can never open a public endpoint; the opt-in SHALL enable public access with a firewall rule per listed range, and clearing it SHALL disable public access again, both as in-place updates. On Google Cloud an instance SHALL be reached over private services access in the environment's network, because Google refuses authorized networks on an instance that uses Private Service Connect; the opt-in SHALL turn on a public address with the listed ranges as its authorized networks, and clearing it SHALL turn the address off, both as in-place updates. That address changes each time it is turned on, so the CLI SHALL read it from the Cloud SQL API and never from the outputs of the apply that turned it on. Without the opt-in on Azure, `deploy` SHALL confirm after the apply that every server reports public access `Disabled`, and SHALL exit 4 naming any server that reports another state or none, before it changes any server's admin password. The databases, their owner roles, `loader`, `analyst`, `provisioner`, `impersonator`, the `REVOKE CONNECT` on every database and the provisioner's default privileges SHALL be created by an idempotent setup script that `ship` runs on the setup host with each instance's master credential, never by the Terraform module and never from a GitHub-hosted runner. The setup host SHALL be the MCP VM when `mcp` is a component, else the platform VM, and the one VM under `minimal`; it SHALL be the only VM that reads the instances' master credentials, so the VM running DAG code holds none when an MCP VM exists, and `ship` SHALL ship it before the other hosts. The setup host SHALL generate the database credentials the stack uses, `AIRFLOW_DB_PASSWORD`, `LOADER_PASSWORD`, `MCP_STATE_DB_PASSWORD`, `MCP_PROVISIONER_PASSWORD` and `MCP_IMPERSONATOR_PASSWORD`, each when its component and warehouse are present, store them in the secrets store and read them back on later ships, so a replaced instance gets the same credentials; its identity SHALL create, write and read exactly those names. On AWS the `log_line_prefix` SHALL be set by the module in the instance's parameter group, because RDS accepts server parameters only there; on Azure by the module as a server configuration and on Google Cloud as a database flag; the Scaleway module sets none.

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

#### Scenario: Opt-in on Google Cloud changes the instance in place

- **WHEN** `database_public_cidrs` is set and then cleared on a Google Cloud environment, with a deploy after each
- **THEN** each plan updates the instance without replacing it, and after the second the instance has no public address

#### Scenario: Network removed on Google Cloud

- **WHEN** `destroy` removes a Google Cloud environment straight after its databases are deleted
- **THEN** the network is deleted too, although Google still lists the private connection as in use

### Requirement: Admin access goes through a tunnel or an opt-in endpoint

Admin access from a laptop SHALL go through a tunnel the cloud offers, SSM port forwarding on AWS. Scaleway offers no SSH and no run-command API to tunnel through; Azure's Run Command carries no stream, and its tunnel service, Bastion, is billed per environment at several times a small environment's cost; Google Cloud's tunnel reaches a VM over port 22, which stays closed; so admin access on all three SHALL go through the instances' public endpoint and SHALL accept SCRAM authentication only; on Scaleway it SHALL verify the server against the instance's own certificate authority, and on Azure, whose server certificates chain to a public root, it SHALL verify the server's name and chain (`verify-full`) against the public CA bundle supplied by `certifi`; on Google Cloud it SHALL verify the server's name and chain (`verify-full`) as "Authenticate deployed PostgreSQL servers" states. On every cloud a public endpoint with an address allow-list SHALL be an explicit opt-in in tfvars, `database_public_cidrs`, and the first deploy after the opt-in is cleared SHALL leave no public endpoint.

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

#### Scenario: Admin on Google Cloud without the opt-in

- **WHEN** an admin connection is opened on Google Cloud while `database_public_cidrs` is empty
- **THEN** the command exits non-zero naming `database_public_cidrs`, and no connection is opened

#### Scenario: Admin on Google Cloud with the opt-in

- **WHEN** `database_public_cidrs` lists the laptop's address and the environment is deployed
- **THEN** the admin connects to the instance's current public address with `verify-full`, and an address outside the list is refused

### Requirement: Backups, deletion protection and a final snapshot

Every managed Postgres instance SHALL have automated backups kept seven days, with point-in-time recovery where the cloud offers it (AWS, Azure and Google Cloud; Scaleway's Managed Databases keep daily backups instead), and `prod` instances SHALL have deletion protection where the cloud offers it. Scaleway's Managed Databases and Azure's Flexible Servers offer none (an Azure resource lock would need rights that let CI lift its own guard), so there `deploy` SHALL refuse with exit 4, naming the instance and applying nothing, a cloud-root plan that deletes or replaces a database instance, and the final snapshot `destroy` takes is the databases' guard on destroy; the runbook SHALL describe replacing an instance by hand after a snapshot. `destroy` SHALL take a final snapshot of each instance and print its identifier before destroying, unless `--delete-data <env>` is given with the environment name. Where the cloud deletes snapshots on a date of its own (Scaleway keeps one at most 365 days and accepts no later date), `destroy` SHALL report that date and how to keep the data longer. Azure deletes a dropped server's backups within days, so there the final snapshot SHALL be a logical dump: `destroy` SHALL run `pg_dump` in custom format for each database on each instance, and `pg_dumpall --roles-only --no-role-passwords` for each instance, whose roles the dumps' grants name, on the setup host, through Run Command with the master credential, and stream each dump into the `backups` container of a storage account in the state resource group, which outlives the environment and on which no CI identity holds a role, under `<project>/<env>/<timestamp>/`, through a token `destroy` mints under the operator's login that can create and write blobs under that path only, for a few hours, and can neither read nor delete; the printed identifiers SHALL be the dumps' blob paths, and there is no expiry date to report. On Google Cloud `prod` instances SHALL have Cloud SQL's own deletion protection, which `destroy` lifts after the final snapshot. That snapshot SHALL be an on-demand backup of each instance, made as a backup of the project so that it outlives the instance, on instances created to retain their backups; `destroy` SHALL wait until each reports success and print its name, and when one fails it SHALL exit 4 naming the instance and destroy nothing. The backup has no expiry, so the runbook SHALL say that it is billed until someone deletes it, and how to delete it. If the setup host does not answer, a dump fails, or a dump is missing or empty afterwards, `destroy` SHALL exit 4 naming the instance and destroy nothing. The runbook SHALL state the dump's measured rate and the manual path for a warehouse too large to dump within the command's window. Before any snapshot, `destroy` SHALL refuse with exit 4 while another run holds a root's Terraform state lock, naming who holds it, since when and the lock object. Without `--delete-data` it SHALL also refuse with exit 4, before any snapshot and again before it changes anything, when the Terraform state holds a database instance the stored outputs do not name. The runbook SHALL hold a restore section; on Azure it restores each instance's roles with `psql`, then `pg_restore`s the dumps into a server `deploy` created, rather than from a point in time or a snapshot. A Google Cloud backup brings the old passwords back with the roles, so the restore section SHALL end with a deploy that sets the administrator to its secret and a ship that sets the stack's credentials.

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
- **THEN** the instance is restored to the chosen point in time on AWS, Azure or Google Cloud, or to the chosen snapshot on Scaleway, and the `state` instance is untouched

#### Scenario: Restore after a destroy

- **WHEN** the restore section is followed after `destroy` under `standard` with the `mcp` component
- **THEN** `warehouse` and `state` are both restored from what `destroy` kept, the final snapshots on AWS, Scaleway and Google Cloud and the dumps with `pg_restore` on Azure, and the MCP starts against them

#### Scenario: Restored RDS instance without a managed master secret

- **WHEN** Terraform is pointed at a restored AWS instance whose RDS-managed master secret is not turned on
- **THEN** Terraform refuses, naming the instance and the command that turns the secret on

#### Scenario: A database the outputs do not name

- **WHEN** `destroy` runs without `--delete-data` and the Terraform state holds a database instance the stored outputs do not name
- **THEN** it exits 4 naming the instance and `vecten deploy`, takes no snapshot and destroys nothing

#### Scenario: Google Cloud final backup

- **WHEN** `destroy --env prod --confirm prod` runs on Google Cloud
- **THEN** an on-demand backup of each instance exists, its name is printed before resources are destroyed, and it is still there, with no expiry date, after the instance is gone

#### Scenario: Google Cloud backup fails

- **WHEN** `destroy --env prod --confirm prod` runs on Google Cloud and a backup does not succeed
- **THEN** the command exits 4 naming the instance, deletion protection is still on, and nothing is destroyed

### Requirement: Secrets never sit in Terraform state

The managed Postgres master password SHALL be managed by the cloud where offered (RDS on AWS). Otherwise (Scaleway, Azure and Google Cloud) Terraform SHALL generate it in memory during the apply, from an ephemeral resource, and hand it to the instance and to its `SETUP_*` secret through write-only arguments, so neither the state nor a plan holds it; raising the instance's password version in tfvars SHALL set a new password on the instance and in its secret together. On Scaleway, Azure and Google Cloud the secret SHALL be the truth: after every apply `deploy` SHALL set each instance's administrator to the password its `SETUP_*` secret holds, through the cloud's database API, before it ships and, on Scaleway, before it hands any VM its key. The provisioner and impersonator credentials SHALL be generated by the setup script on the VM, never by Terraform. The state bucket SHALL be private and versioned, and encrypted where the cloud offers it. The Snowflake Terraform credential, `DEPLOY_SNOWFLAKE_USER` and `DEPLOY_SNOWFLAKE_PRIVATE_KEY` in the `deploy` scope, SHALL live in the cloud secrets store and be read by the apply workflow under its deploy identity.

#### Scenario: State inspected

- **WHEN** the Terraform state is read
- **THEN** it holds no database password, provisioner or impersonator credential, and on Scaleway no VM key

#### Scenario: Scaleway apply stopped between the instance and its secret

- **WHEN** a Scaleway apply sets an instance's admin password and fails before writing its `SETUP_*` secret version, and the next `deploy --env prod` writes the secret version with a new password
- **THEN** after that deploy the instance and the secret hold the same password

#### Scenario: Azure apply stopped between the instance and its secret

- **WHEN** an Azure apply sets an instance's admin password and fails before writing its `SETUP_*` secret version, and the next `deploy --env prod` writes the secret version with a new password
- **THEN** after that deploy the instance and the secret hold the same password

#### Scenario: Google Cloud apply stopped between the instance and its secret

- **WHEN** an apply on Google Cloud sets an instance's password and stops before it writes the secret, and `deploy` runs again
- **THEN** the instance's administrator has the password the `SETUP_*` secret holds before anything ships

### Requirement: Sizing tiers

A `size` of `small`, `medium` or `large`, derived from `users`, SHALL select, from a table in the package, the MCP VM class, the `warehouse` instance class and storage, the Snowflake warehouse size, and the per-tier connection budget on each cloud. The platform VM SHALL default to `small`, because it scales with concurrent syncs, not users, and SHALL be overridable in tfvars. The `state` instance SHALL be the smallest class that holds the state databases' connections, on every tier: `db.t4g.micro` on AWS, `DB-PLAY2-NANO` on Scaleway, whose smaller `DB-PLAY2-PICO` admits too few, and `B_Standard_B2s` on Azure, whose smaller `B_Standard_B1ms` admits 50 connections, and `db-custom-1-3840` on Google Cloud, whose shared-core classes admit 25 and 50 by default. Google Cloud instances SHALL set the Enterprise edition explicitly, because PostgreSQL 16 and later default to an edition that refuses these classes. Under `minimal` on a Postgres project with the platform, the `state` instance holds the warehouse and SHALL take the tier's warehouse storage and the tier's minimal class, which is the warehouse class on AWS and on Scaleway, Azure and Google Cloud the warehouse class or, where that class is smaller than the state class, the state class, because the tier's connection budget is sized for that class and the state databases share it. Under `minimal` the one VM SHALL have at least 8 GB (`DEV1-L` on Scaleway), and a project under `minimal` SHALL cost no more than the same project under `standard`.

#### Scenario: Tier applied

- **WHEN** `deploy --env prod` runs with `size = "medium"` for a project with both components
- **THEN** the MCP VM and the `warehouse` instance are the medium entries of the package table for that cloud
- **AND** the platform VM is the small entry and the `state` instance the cloud's state class

#### Scenario: Connection budget

- **WHEN** the `large` tier is deployed with its documented user count
- **THEN** the pool caps sum to less than the instance's connection limit

### Requirement: Pools fit the connection budget, storage grows

Per-person connection pools and the Airflow pool SHALL be capped so their sum fits the tier's connection budget. Storage auto-grow SHALL be enabled on AWS, Azure and Google Cloud, where a disk it has grown SHALL cause no change in a later plan; Scaleway SHALL get a fixed volume per tier. Changing `size` and running `deploy` SHALL resize in place. On Azure, whose provider replaces a server asked for less storage than it holds, `deploy`, the pull-request plan included, SHALL read each existing server's storage through the environment group, which the plan identity reads, and ask for the larger of that and the tier's, so a larger tier grows the disk and a disk auto-grow raised keeps its size.

#### Scenario: Resize

- **WHEN** `size` changes from `small` to `medium` and `deploy --env prod` runs
- **THEN** the plan shows the VM and instance class changes and no resource is destroyed

#### Scenario: Azure storage never shrinks

- **WHEN** `size` changes from `small` to `medium` on Azure, and separately when auto-grow has already raised a server past its tier's storage
- **THEN** the first plan grows the warehouse server to the `medium` storage in place, and the second asks for the storage the server holds, so no server is replaced

#### Scenario: Google Cloud storage never shrinks

- **WHEN** auto-grow has raised a Google Cloud instance's disk above the tier's size and `deploy` runs
- **THEN** the plan changes no disk size and replaces no instance

### Requirement: Per-cloud services

Each module SHALL use these services: AWS: EC2 with Elastic IP, RDS, Secrets Manager, S3, Route 53. Scaleway: Instance with flexible IP, Managed Database for PostgreSQL, Secret Manager, Object Storage, Domains and DNS. Azure: Virtual Machine with a static public IP, Azure Database for PostgreSQL flexible server, Key Vault, Blob Storage, Azure DNS. Google Cloud: Compute Engine VM with a static external address, Cloud SQL for PostgreSQL, Secret Manager, Cloud Storage, Cloud DNS.

#### Scenario: AWS resources

- **WHEN** the AWS module is applied
- **THEN** each VM is an EC2 instance with an Elastic IP, Postgres is RDS, secrets are in Secrets Manager, the bucket is S3 and the records are in Route 53

#### Scenario: Scaleway resources

- **WHEN** the Scaleway module is applied
- **THEN** each VM is an Instance with a flexible IP, Postgres is Managed Database for PostgreSQL, secrets are in Secret Manager, the bucket is Object Storage and the records are in Domains and DNS

#### Scenario: Azure resources

- **WHEN** the Azure module is applied
- **THEN** each VM is a Virtual Machine with a static public IP, Postgres is a flexible server, secrets are in Key Vault, the bucket is a Blob container and the records are in Azure DNS

#### Scenario: Google Cloud resources

- **WHEN** a Google Cloud environment is deployed
- **THEN** its resources are of the listed Google Cloud services, and no Kubernetes cluster, load balancer or NAT gateway exists

### Requirement: Per-environment configuration and state

Each environment SHALL have its own `deploy/envs/<env>.tfvars`, carrying domain and DNS zone, region, GitHub repository, components and profile, and the Snowflake account for Snowflake projects, and its own Terraform state in a per-environment bucket in the chosen cloud's object storage. The same file SHALL carry the environment's optional settings, among them `platform_size`, `root_volume_size_gb` and `dags_paused_at_creation`. `ship` SHALL read the last of these, and Terraform does not use it. On Scaleway that bucket SHALL sit in a state project of its own, apart from the environment's resources project, so that no VM key, which reaches the resources project only, can reach the state; `bootstrap` SHALL claim each project by a marker in its description and refuse a project of the expected name that carries another. On Azure the state storage account SHALL sit in a state resource group of its own, apart from the environment's resource group, with shared-key access disabled so every access goes through an identity, and no host identity SHALL hold a role on it. On Google Cloud the state bucket SHALL sit in the environment's project, with uniform access, versioning and public access prevention on, and neither a host account nor a runtime account SHALL hold a role on it; the tfvars SHALL also carry `gcp_project`, and `dns_zone_project` when the zone is in another project. `prod` is filled from the deploy answers by `init` or `init --deploy`; other environments copy it.

#### Scenario: Prod from the deploy answers

- **WHEN** the deploy layer has been rendered by `init` or `init --deploy`
- **THEN** `deploy/envs/prod.tfvars` is complete and `deploy --env prod` needs no edit to it

#### Scenario: Optional settings differ between environments

- **WHEN** `deploy/envs/staging.tfvars` sets `dags_paused_at_creation = true` and `root_volume_size_gb = 60`, and `deploy/envs/prod.tfvars` sets neither
- **THEN** staging's DAGs start paused on 60 GB root volumes, while prod's start unpaused on 30 GB volumes

#### Scenario: Host reads the state on Azure

- **WHEN** code on an Azure VM asks for the environment's Terraform state blob
- **THEN** Azure refuses the read

#### Scenario: Host reads the state on Google Cloud

- **WHEN** code on a Google Cloud VM reads an object in the state bucket, as the host account or the runtime account
- **THEN** Google refuses the request

### Requirement: CI deploys over OIDC where the cloud offers it, applying only on dispatch

The rendered GitHub Actions workflows SHALL authenticate to the chosen cloud through OIDC with no long-lived keys where the cloud offers OIDC federation (AWS, Azure and Google Cloud). On Azure the deploy and plan identities SHALL be user-assigned managed identities with GitHub federated credentials, needing no app registration and no tenant-level object, and no GitHub secret SHALL hold an Azure credential. On Google Cloud they SHALL be the service accounts `vecten-deploy` and `vecten-plan`, which jobs act as through a workload identity pool whose provider admits only the repository with the recorded numeric owner and repository IDs; no key SHALL be created for either, no GitHub secret SHALL hold a Google credential, and a job SHALL sign in once, through a credentials file that renews itself. Scaleway IAM offers none, so there `bootstrap` SHALL store scoped API keys as GitHub secrets: the deploy key as secrets of the GitHub environment, which GitHub hands only to jobs that declare it, and the plan key as repository secrets. Neither key SHALL hold IAM rights, both SHALL expire, a rerun of `bootstrap` SHALL rotate them, and a workflow SHALL hand a key only to the step that runs `vecten`. Pull requests and pushes to main SHALL run the plan only, under a read-only plan identity that reads no secret and writes nothing but the Terraform state lock, except as this requirement states for Azure, and SHALL plan the cloud root only; a Snowflake root is planned when the apply workflow is dispatched. On Azure Terraform's backend locks by leasing the state blob itself, so the plan identity's lease right SHALL be limited to the environment's state blobs and to listings under their key, and it can therefore also overwrite the state blob; the state account's blob versioning SHALL keep every earlier version recoverable. The Scaleway plan identity reads nothing outside the state, and the Azure plan identity cannot read Key Vault secret values, which Terraform reads to refresh a secret, so pull-request plans on both SHALL run without a refresh. The Google Cloud plan identity SHALL read the environment's state, SHALL write only the lock object beside it, and SHALL read every resource's settings but no secret value, so its plans refresh. Releasing its own lock takes the right to delete that object, so it can also remove a lock another run holds. The apply workflow, which applies and then ships each component, SHALL run only when dispatched, under the deploy identity, which trusts only jobs that declare the environment. Only the chosen cloud's workflows SHALL be rendered. Apply, deploy and ship runs SHALL share one concurrency group per environment, so two runs never apply or ship to the same environment at once.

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

- **WHEN** the rendered workflows and secrets of an AWS, Azure or Google Cloud project are inspected
- **THEN** no cloud access key, client secret or service account key is stored; trust is OIDC only

#### Scenario: Credentials in the repository on Scaleway

- **WHEN** the rendered workflows and secrets of a Scaleway project are inspected
- **THEN** the only cloud keys are the deploy key in the GitHub environment's secrets and the plan key in the repository's secrets, both expiring and neither holding IAM rights
- **AND** the plan job declares no environment, and each key reaches only the step that runs `vecten`

#### Scenario: Azure plan identity outside the state blob

- **WHEN** the Azure plan identity writes a blob in the state container other than its environment's state, or reads a Key Vault secret
- **THEN** Azure refuses the request

#### Scenario: Google Cloud plan identity and the state

- **WHEN** the Google Cloud plan identity overwrites or deletes its environment's state, or writes any object in the state bucket other than the lock
- **THEN** Google refuses the request, and a plan by the same identity still takes and releases the lock

#### Scenario: Another repository on Google Cloud

- **WHEN** a job of a repository of the same name but another numeric ID asks to act as `vecten-deploy`
- **THEN** Google refuses the sign-in

#### Scenario: Job longer than an hour on Google Cloud

- **WHEN** a dispatched apply on Google Cloud runs for 75 minutes
- **THEN** its Google calls still succeed, with no second sign-in step

### Requirement: Authenticate deployed PostgreSQL servers

Each client connecting to deployed PostgreSQL SHALL verify the server certificate before authentication. AWS RDS and Azure SHALL use hostname and certificate-chain verification. Google Cloud SHALL use hostname and certificate-chain verification against Google's published Cloud SQL CA bundle, with instances on the shared CA and with the name exactly as the Cloud SQL API returns it, its trailing dot included; the client SHALL take the address separately, because the name does not resolve by itself. Scaleway managed databases SHALL use their own instance CA. A laptop stack SHALL continue to work with its local PostgreSQL container.

#### Scenario: Upgrade an existing environment

- **WHEN** a project with 0.2.0 Terraform outputs ships the updated stack
- **THEN** the release carries the CA for each managed instance and the setup and runtime clients reconnect using that CA without replacing the database

#### Scenario: Certificate is untrusted

- **WHEN** a deployed connection for setup, backup, administration, Airflow, MCP, dlt or dbt receives an untrusted certificate
- **THEN** the connection fails without retrying in a weaker TLS mode

#### Scenario: Administrator connects through AWS port forwarding

- **WHEN** an administrator connects to RDS through the tunnel on their laptop
- **THEN** the client connects to the loopback address and verifies the certificate against the original RDS endpoint name

#### Scenario: Name without its dot on Google Cloud

- **WHEN** a client connects to a Cloud SQL instance with the certificate's name stripped of its trailing dot
- **THEN** the connection is refused as a name mismatch, and the settings vecten generates keep the dot

### Requirement: Root volume size per environment

Every VM's root volume SHALL be sized by `root_volume_size_gb` in the environment's tfvars: GiB on AWS, where the volume is an encrypted gp3 volume, GB on Azure, where it is the VM's Standard SSD OS disk, GB on Google Cloud, where it is a balanced persistent disk, and GB on Scaleway. The setting SHALL be optional, with a default of 30. Every cloud module SHALL refuse a value below 30 or one that is not a whole number, because no EBS, Azure managed disk, Google persistent disk or SBS volume shrinks. The AWS module SHALL also refuse a value above 16384, the gp3 maximum. The thin root SHALL pass the tfvars value to the module, and a missing value SHALL leave the module's default.

#### Scenario: Default

- **WHEN** an environment whose tfvars do not set `root_volume_size_gb` is deployed
- **THEN** every VM's root volume is 30 GB

#### Scenario: Larger volume

- **WHEN** `deploy/envs/prod.tfvars` sets `root_volume_size_gb = 80` and `deploy --env prod` runs on AWS
- **THEN** the plan sets every host's root volume to 80 GiB, still encrypted gp3

#### Scenario: Too small

- **WHEN** the tfvars set `root_volume_size_gb = 20`
- **THEN** the plan fails on the variable's validation and nothing is applied
