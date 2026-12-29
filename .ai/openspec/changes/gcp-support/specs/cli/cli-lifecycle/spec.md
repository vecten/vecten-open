## MODIFIED Requirements

### Requirement: answer records the intake

`answer <key> <value>` SHALL record one intake answer in `vecten-answers.yml` in the current directory, outside a project for the local intake and inside one for the deploy questions, and SHALL refuse an unknown key or a value outside that key's allowed answers. `next` reads this file, `init` consumes the local answers and `init --deploy` the deploy answers.

#### Scenario: Record an answer

- **WHEN** `answer cloud aws` is run inside a project whose local loop is clear
- **THEN** the project's `vecten-answers.yml` holds `cloud: aws`
- **AND** `next` no longer reports the cloud question

#### Scenario: Azure answer

- **WHEN** `answer cloud azure` is run inside a project whose local loop is clear
- **THEN** the project's `vecten-answers.yml` holds `cloud: azure`

#### Scenario: Invalid answer

- **WHEN** `answer cloud digitalocean` is run
- **THEN** the command exits non-zero, lists the accepted answers `aws`, `scaleway`, `azure`, `gcp` and `none`, and the file is unchanged

#### Scenario: Google Cloud answer

- **WHEN** `answer cloud gcp` is run inside a project whose local loop is clear
- **THEN** the project's `vecten-answers.yml` holds `cloud: gcp`

### Requirement: estimate prints approximate hosting cost

`estimate [--cloud <cloud>] [--size <tier>] [--components <list>] [--profile <profile>]` SHALL print the approximate monthly hosting cost per cloud and per sizing tier for the given components and profile, `small`, both components and `standard` when none is given, with the `minimal` figure shown beside it, together with the date each cloud's figures were gathered, from a table in the installed package.

#### Scenario: Estimate carries its date

- **WHEN** `estimate --json` is run
- **THEN** the output lists a figure for each of the four clouds, each with the date its figures were gathered

#### Scenario: Minimal estimate

- **WHEN** `estimate --profile minimal --json` is run
- **THEN** each cloud's figure is lower than the `standard` figure for the same tier, by the second VM and the second instance

### Requirement: bootstrap prepares an environment for CI

`bootstrap --env <env>` SHALL run from the laptop with the human's cloud login and create, through the provider, the environment's state bucket, its secrets store and the identities the project's GitHub repository deploys and plans with, then SHALL set the variables and secrets the workflows read. On AWS those identities are an OIDC trust and the roles it lets the workflows assume. On Azure, where the human needs Owner on the subscription, `bootstrap` SHALL create the environment's resource group and a state resource group; in the state group the state storage account and a backups storage account for the final dumps, both with shared-key access disabled and blob versioning on; one Key Vault per secret scope in the environment's group, recovering a soft-deleted vault of the same name rather than failing; a subscription-level role holding blob data actions only, through which hosts write their prefixes; and the `deploy` and `plan` user-assigned managed identities with GitHub federated credentials and the roles the `shared/deploy` spec states. Owner on Azure grants no data access, so `bootstrap` SHALL give the deploy identity and the principal running it Storage Blob Data Contributor on the environment's resource group, for the bundles and the environment's container, and SHALL also give the principal running it Key Vault Secrets Officer on the vaults, Storage Blob Data Contributor on the state container, and Storage Blob Data Contributor and Storage Blob Delegator on the backups account; a second operator gets the same by running `bootstrap`, which never removes an earlier operator's roles. Name prefixes alone can collide, so `bootstrap` SHALL name the groups `<prefix>-<hash>` and `<prefix>-<hash>-state`, the hash of the subscription, project and environment, record both names, and tag each group with its role. Before any write, and again at the write itself, it SHALL refuse with exit 4 a group of its name whose tags name another project, environment or role, or carry no vecten tags, writing nothing to it. Azure offers no conditional create for a resource group, so a group made by someone else under this exact name in the instant between that last read and the write is outside this guarantee; only a bootstrap of the same environment derives the name, and it writes the same tags; it SHALL refuse an environment whose name ends in `-state`. It SHALL set the deploy identity's client ID, the tenant and the subscription as variables of the GitHub environment and, for the plan job, which declares no environment, the plan identity's client ID, the tenant and the subscription as repository variables named per environment, and store no Azure credential in GitHub. On Azure it SHALL also find the Azure DNS zone named by the tfvars' `dns_zone` in the subscription, grant the deploy identity DNS Zone Contributor on it and record its resource group; when the subscription holds no such zone it SHALL exit 3 naming the zone and create nothing. On Google Cloud, where the human needs Owner on the project the tfvars name as `gcp_project` and no organization role, `bootstrap` SHALL enable the APIs the environment uses and create, in that project, the state bucket, a workload identity pool with a GitHub provider, the `vecten-deploy` and `vecten-plan` service accounts, and the host and runtime accounts of each host, with the roles the `shared/deploy` spec states. It SHALL give the principal running it access to the secrets and to the environment's buckets, and never remove an earlier operator's. It SHALL set the provider's name, the two accounts' addresses and the project as GitHub variables, and store no Google credential in GitHub. It SHALL also find the Cloud DNS zone named by the tfvars' `dns_zone`, in the project `dns_zone_project` names or else in the environment's, define the DNS role in the zone's project and bind it to the deploy identity on the zone; when there is no such zone it SHALL exit 3 naming the zone and create nothing. A new grant can be refused for some minutes, so `bootstrap` SHALL end only once the deploy identity's rights have answered several times in a row, or say after a limit which have not. A change of components or profile that adds a host needs `bootstrap` again before `deploy`, and an account whose host has left the Terraform state SHALL be removed by the next run, its bindings first. When the state exists and cannot be read as Terraform state, `bootstrap` SHALL stop and remove no account. On Scaleway, whose IAM offers no OIDC federation, `bootstrap` SHALL create the environment's resources and state projects, IAM applications for deploying, for pull-request plans and for each host, their policies and expiring keys, and SHALL store the deploy key as GitHub environment secrets, the plan key as repository secrets and each host's key in the `deploy` scope of the secrets store, as the `shared/deploy` spec states. On Scaleway it SHALL also find, through the Domains and DNS API, the organization's project holding the tfvars' `dns_zone`, grant the deploy key DNS rights there and record it, so the rendered tfvars need no edit; when no project of the organization holds the zone it SHALL exit 3 naming the zone and create nothing. It SHALL be safe to run again and SHALL record `bootstrapped = true` under `[environments.<env>]` in `vecten.toml`, with any non-secret ids the provider needs later.

#### Scenario: First bootstrap

- **WHEN** `bootstrap --env prod` runs with the human logged in to the cloud's CLI
- **THEN** the state bucket, secrets store and CI identities exist and the workflows' variables and secrets are set

#### Scenario: Second run

- **WHEN** `bootstrap --env prod` runs again
- **THEN** nothing is recreated and the command exits 0

#### Scenario: First bootstrap on Azure

- **WHEN** `bootstrap --env prod` runs on Azure with the human signed in to `az` as an Owner of the subscription
- **THEN** the state and backups accounts, the five vaults and the two managed identities exist, the GitHub variables are set, and the repository holds no Azure secret

#### Scenario: Soft-deleted vault on Azure

- **WHEN** `bootstrap --env prod` runs on Azure after an earlier environment of the same project and name left its vaults soft-deleted
- **THEN** the vaults are recovered, with their secrets, and the command exits 0

#### Scenario: DNS zone missing on Azure

- **WHEN** `bootstrap --env prod` runs on Azure and the subscription holds no Azure DNS zone named by the tfvars' `dns_zone`
- **THEN** the command exits 3 naming the zone, and nothing is created

#### Scenario: DNS zone missing on Scaleway

- **WHEN** `bootstrap --env prod` runs on Scaleway and no project of the organization holds the tfvars' `dns_zone`
- **THEN** the command exits 3 naming the zone, and nothing is created

#### Scenario: Key rotation on Scaleway

- **WHEN** `bootstrap --env prod` runs on Scaleway within 30 days of a key's expiry
- **THEN** that key gets a successor in the same place and the old key stays valid; a later `bootstrap` run deletes it: a deploy or plan key on the next run, so a workflow run already under way finishes with it, and a host's key on the first run after the host acknowledged its successor

#### Scenario: Key expiry warning on Scaleway

- **WHEN** a key `bootstrap` created on Scaleway expires within 30 days, by the expiry it recorded under `cloud_ids` in `vecten.toml`
- **THEN** `next` leads with `vecten bootstrap --env prod`, and `deploy --env prod` prints a warning naming the key and its expiry date and still deploys

#### Scenario: First bootstrap on Google Cloud

- **WHEN** `bootstrap --env prod` runs on Google Cloud with the human signed in as an Owner of the project and holding no organization role
- **THEN** the state bucket, the identity pool, the deploy and plan accounts and two accounts per host exist, the GitHub variables are set, and no service account key exists

#### Scenario: DNS zone missing on Google Cloud

- **WHEN** `bootstrap --env prod` runs on Google Cloud and no Cloud DNS zone matches the tfvars' `dns_zone`
- **THEN** the command exits 3 naming the zone and the project it searched, and nothing is created

#### Scenario: Project not named on Google Cloud

- **WHEN** `bootstrap --env prod` runs on Google Cloud while `gcp_project` in the tfvars is empty
- **THEN** the command exits 3 naming `gcp_project`, and nothing is created

#### Scenario: Host removed on Google Cloud

- **WHEN** an environment moves from `standard` to `minimal`, is deployed, and `bootstrap` runs again
- **THEN** the bindings of the removed host's two accounts are gone, and then the accounts

### Requirement: user add-admin

`vecten user add-admin <firstname>` SHALL create the warehouse account `admin_<firstname>` with full warehouse privileges, from the laptop over the environment's master credential, never through the `mcp` component: through the cloud's tunnel on AWS, and on Scaleway, which offers none, Azure, whose tunnel service is billed per environment, and Google Cloud, whose tunnel needs SSH on a host, over the instance's opt-in public endpoint, refusing while `database_public_cidrs` in tfvars is empty. On an MCP-only project over an existing warehouse it SHALL refuse with a message that the admin already has an account there.

#### Scenario: Admin account on a bootstrapped warehouse

- **WHEN** `vecten user add-admin jane --env prod` runs on a project with the `platform` component
- **THEN** `admin_jane` exists in the warehouse with full privileges
- **AND** the `mcp` component has no principal named `admin_jane`

#### Scenario: Scaleway without a public endpoint

- **WHEN** `vecten user add-admin jane --env prod` runs on a Scaleway project whose `deploy/envs/prod.tfvars` leaves `database_public_cidrs` empty
- **THEN** the command exits non-zero naming `database_public_cidrs`, and nothing is created

#### Scenario: Azure without a public endpoint

- **WHEN** `vecten user add-admin jane --env prod` runs on an Azure project whose `deploy/envs/prod.tfvars` leaves `database_public_cidrs` empty
- **THEN** the command exits non-zero naming `database_public_cidrs`, and nothing is created

#### Scenario: Existing warehouse

- **WHEN** `vecten user add-admin jane` runs on a project rendered with `--has-warehouse yes`
- **THEN** the command exits non-zero and says the admin already has an account on the existing warehouse

#### Scenario: Google Cloud without a public endpoint

- **WHEN** `vecten user add-admin jane --env prod` runs on a Google Cloud project whose `deploy/envs/prod.tfvars` leaves `database_public_cidrs` empty
- **THEN** the command exits non-zero naming `database_public_cidrs`, and nothing is created
