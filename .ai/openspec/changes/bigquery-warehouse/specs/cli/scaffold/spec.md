## ADDED Requirements

### Requirement: BigQuery root is rendered for BigQuery platforms

The rendered project SHALL contain `deploy/terraform/bigquery/` only when `warehouse` is `bigquery` and the `platform` component is present, beside the chosen cloud's root.

#### Scenario: Google Cloud with BigQuery

- **WHEN** `init` is run with `cloud=gcp`, `warehouse=bigquery` and both components
- **THEN** `deploy/terraform/gcp/` and `deploy/terraform/bigquery/` both exist, and no `deploy/terraform/snowflake/` does

#### Scenario: MCP-only over an existing BigQuery

- **WHEN** `init` is run with `has_warehouse=yes` against a BigQuery project
- **THEN** no `deploy/terraform/bigquery/` is rendered

## MODIFIED Requirements

### Requirement: Scaffold parameters are the intake answers

The scaffold SHALL take these parameters and no others: `cloud` (`aws`, `scaleway` or `azure`), `region` (defaulting per cloud), `warehouse` (`postgres` by default, `snowflake` or `bigquery`), `project_name`, `domain`, `dns_zone`, `github_repository`, `users`, `sources` (a list of names, possibly empty), `size` (`small`, `medium` or `large`, derived from `users` unless given), `components`, `profile`, `has_warehouse` and `warehouse_url`. Any other setting SHALL take a default at render time.

#### Scenario: Defaults

- **WHEN** `init` is given no warehouse, no region, no size, no components and no profile, with a small number of users
- **THEN** the project renders for Postgres in the chosen cloud's default region at the `small` tier with both components under the `standard` profile

#### Scenario: Azure default region

- **WHEN** `init` is given `cloud=azure` and no region
- **THEN** the project's `deploy/envs/prod.tfvars` names `germanywestcentral`

#### Scenario: Unsupported cloud

- **WHEN** `cloud` is given as `digitalocean`
- **THEN** the render is refused with a message listing the three supported clouds

#### Scenario: Unsupported warehouse

- **WHEN** `warehouse` is given as `redshift`
- **THEN** the render is refused with a message listing `postgres`, `snowflake` and `bigquery`

#### Scenario: Unknown component

- **WHEN** `components` names anything other than `platform` and `mcp`
- **THEN** the render is refused with a message listing the two components

### Requirement: Rendered project layout

A rendered project SHALL contain `orchestration/` with `docker-compose.override.yml`, `osi/` with `datasets.json` and `metrics.json`, `evals/`, `skills/`, `docs/` with `schema-convention.md` and `runbook.md`, `.github/workflows/` with the ci workflow, `CLAUDE.md` and `vecten.toml`. With the `platform` component it SHALL also contain `connectors/`, `orchestration/dags/`, `dbt/` and `.mcp.json`, which declares the Airflow and dbt MCP servers. The deploy layer is rendered separately.

#### Scenario: Layout after init with both components

- **WHEN** `init` completes for any cloud and warehouse with both components and the deploy answers present
- **THEN** each path listed in the requirement exists in the project root
- **AND** `.github/workflows/` contains the ci, terraform-plan, ship, terraform-apply and deploy-platform workflows

#### Scenario: MCP-only layout

- **WHEN** `init` completes with `components = ["mcp"]`
- **THEN** `connectors/`, `orchestration/dags/`, `dbt/` and `.mcp.json` are absent
- **AND** `orchestration/docker-compose.yml` carries the `mcp` and `local` profiles only
- **AND** `osi/datasets.json` and `osi/metrics.json` exist as empty documents

#### Scenario: Environment file filled

- **WHEN** `deploy/envs/prod.tfvars` is opened after `init`
- **THEN** it holds the domain, the DNS zone, the region, the GitHub repository, the components and the profile
- **AND** a Snowflake project's file also holds the Snowflake account, and a BigQuery project's file holds `bigquery_project` and `bigquery_location`
