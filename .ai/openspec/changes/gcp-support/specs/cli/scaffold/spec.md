## MODIFIED Requirements

### Requirement: Scaffold parameters are the intake answers

The scaffold SHALL take these parameters and no others: `cloud` (`aws`, `scaleway`, `azure` or `gcp`), `region` (defaulting per cloud), `warehouse` (`postgres` by default or `snowflake`), `project_name`, `domain`, `dns_zone`, `github_repository`, `users`, `sources` (a list of names, possibly empty), `size` (`small`, `medium` or `large`, derived from `users` unless given), `components`, `profile`, `has_warehouse` and `warehouse_url`. Any other setting SHALL take a default at render time. On Google Cloud `deploy/envs/prod.tfvars` SHALL carry an empty `gcp_project` for the operator to fill, and `next` SHALL ask for it before it offers `bootstrap`.

#### Scenario: Defaults

- **WHEN** `init` is given no warehouse, no region, no size, no components and no profile, with a small number of users
- **THEN** the project renders for Postgres in the chosen cloud's default region at the `small` tier with both components under the `standard` profile

#### Scenario: Azure default region

- **WHEN** `init` is given `cloud=azure` and no region
- **THEN** the project's `deploy/envs/prod.tfvars` names `germanywestcentral`

#### Scenario: Unsupported cloud

- **WHEN** `cloud` is given as `digitalocean`
- **THEN** the render is refused with a message listing the four supported clouds

#### Scenario: Unsupported warehouse

- **WHEN** `warehouse` is given as `bigquery`
- **THEN** the render is refused with a message listing `postgres` and `snowflake`

#### Scenario: Unknown component

- **WHEN** `components` names anything other than `platform` and `mcp`
- **THEN** the render is refused with a message listing the two components

#### Scenario: Google Cloud default region

- **WHEN** `init` is given `cloud=gcp` and no region
- **THEN** the project's `deploy/envs/prod.tfvars` names `europe-west3`

### Requirement: Only the chosen cloud is rendered

The rendered project SHALL contain `deploy/terraform/<cloud>/` for the chosen cloud only, and `deploy/terraform/snowflake/` only when `warehouse` is `snowflake` and the `platform` component is present. Terraform and workflow files for other clouds MUST NOT be present.

#### Scenario: AWS with Postgres

- **WHEN** `init` is run with `cloud=aws` and `warehouse=postgres`
- **THEN** `deploy/terraform/aws/` exists
- **AND** no `deploy/terraform/scaleway/`, `azure/` or `snowflake/` exists

#### Scenario: Scaleway with Snowflake

- **WHEN** `init` is run with `cloud=scaleway` and `warehouse=snowflake` and both components
- **THEN** `deploy/terraform/scaleway/` and `deploy/terraform/snowflake/` both exist

#### Scenario: Azure with Postgres

- **WHEN** `init` is run with `cloud=azure` and `warehouse=postgres` and both components
- **THEN** `deploy/terraform/azure/` exists and the workflows sign in to Azure with the job's OIDC token, holding no Azure secret
- **AND** no `deploy/terraform/aws/`, `scaleway/` or `snowflake/` exists, and no workflow names AWS or Scaleway credentials

#### Scenario: MCP-only over an existing Snowflake

- **WHEN** `init` is run with `has_warehouse=yes` against a Snowflake account
- **THEN** no `deploy/terraform/snowflake/` is rendered, because the warehouse already exists

#### Scenario: Google Cloud with Postgres

- **WHEN** `init` is run with `cloud=gcp` and `warehouse=postgres` and both components
- **THEN** `deploy/terraform/gcp/` exists and the workflows sign in to Google Cloud with the job's OIDC token, holding no Google secret
- **AND** no `deploy/terraform/aws/`, `scaleway/`, `azure/` or `snowflake/` exists, and no workflow names another cloud's credentials
