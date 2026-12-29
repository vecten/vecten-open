## ADDED Requirements

### Requirement: BigQuery project per environment

With `warehouse = "bigquery"` each environment's tfvars SHALL carry `bigquery_project`, where its datasets live, `bigquery_location`, and optionally `bigquery_job_project`, where its queries are billed and which defaults to the data project. On a Google Cloud deployment `bigquery_project` SHALL default to the environment's own project. `bigquery_location` SHALL have no default, because a dataset's location is fixed when it is created. `deploy` SHALL refuse with exit 3 a missing value, and with exit 4 two environments that name one `bigquery_project`, before any Terraform runs.

#### Scenario: Location missing

- **WHEN** `deploy --env prod` runs on a BigQuery project whose tfvars name no `bigquery_location`
- **THEN** the command exits 3 naming it, and Terraform does not run

#### Scenario: Two environments on one data project

- **WHEN** `dev` and `prod` name the same `bigquery_project`
- **THEN** `deploy` exits 4 naming both environments, and nothing is created

### Requirement: BigQuery module

When the warehouse is BigQuery and the `platform` component is present, `deploy` SHALL also apply a BigQuery module with a state of its own. It SHALL create at the environment's location, with the labels `vecten_project` and `vecten_env`, the datasets `staging`, `snapshots`, `core` and `marts`, the datasets of every declared area, and for each connector `raw_<source>` and `raw_<source>_staging`, which dlt's merge needs. It SHALL give the loader write access on each, and the MCP's access role on `staging`, `snapshots`, `core`, `marts` and the area datasets. It SHALL give that role on `raw_<source>` only when the connector's `access.groups` names a group, never on `raw_<source>_staging`, and never on the project. The module SHALL add its own entries to a dataset's access list and SHALL leave every other entry in place, because the MCP writes the groups' entries to the same list.

`deploy` SHALL refuse with exit 4 a plan that takes the MCP's role from a raw dataset on which a group of the environment still has access, naming the dataset, the groups and the command that revokes each, because the MCP could no longer revoke them afterwards. A connector removed from the project SHALL keep its datasets and their data, and `deploy` SHALL name them.

`destroy` SHALL keep the datasets unless `--delete-data <env>` is given. With it, `destroy` SHALL delete only datasets that carry the environment's labels. An MCP-only project over an existing warehouse has no BigQuery module, so `destroy` SHALL change no dataset there.

#### Scenario: BigQuery project deploy

- **WHEN** `deploy --env prod` applies for a BigQuery project with a `hubspot` connector whose `access.groups` is `[]`
- **THEN** the datasets exist at the configured location, `raw_hubspot_staging` among them, and the MCP's identity holds its role on `core` and `marts` and on neither HubSpot dataset
- **AND** no cloud creates a warehouse instance

#### Scenario: Raw access declared

- **WHEN** `access.groups = ["sales"]` is set for `hubspot` and `deploy` runs
- **THEN** the MCP's identity holds its role on `raw_hubspot`, and `vecten grant --schema raw_hubspot` for `sales` succeeds

#### Scenario: Raw access removed while a group still reads

- **WHEN** `access.groups` of `hubspot` is emptied while `sales` still has access to `raw_hubspot`, and `deploy` runs
- **THEN** the command exits 4 naming `raw_hubspot`, `sales` and the revoke command, and nothing is applied

#### Scenario: Raw access removed after the revoke

- **WHEN** the grant is revoked through the MCP and `deploy` runs again
- **THEN** the MCP's identity loses its role on `raw_hubspot`, and no group of the environment has access to it

#### Scenario: Group's access survives a deploy

- **WHEN** the MCP has given `sales` access to `marts` and `deploy` applies the module again
- **THEN** `sales` still has access to `marts`

#### Scenario: Destroy keeps the BigQuery datasets

- **WHEN** `destroy --env prod --confirm prod` runs without `--delete-data`
- **THEN** every dataset still exists, and the result says that they were kept

### Requirement: BigQuery identities and credentials

The loader and the MCP SHALL be Google identities. On a Google Cloud deployment they SHALL be the runtime accounts of the platform host and the MCP host, and no key SHALL exist. On any other host the operator SHALL store a Google credential configuration per component, `GOOGLE_CREDENTIALS_JSON` for the platform and `MCP_GOOGLE_CREDENTIALS_JSON` for the MCP, whose names put each in its own scope, SHALL name the two identities in the tfvars as `bigquery_loader_member` and `bigquery_provisioner_member`, and SHALL store the credential the module is applied with as `DEPLOY_GOOGLE_CREDENTIALS`; `deploy` SHALL refuse with exit 3 before any Terraform runs when one is missing.

On Google Cloud `bootstrap` SHALL enable the BigQuery API and create, in the data project, the MCP's access role and the loader's and the deploy identity's project bindings. The deploy identity SHALL hold BigQuery Admin on the data project and SHALL still set no project policy. An environment whose warehouse is not BigQuery SHALL get none of these.

Under `minimal` one host runs both components, so the MCP's identity there also holds the loader's rights. The documentation SHALL say so and recommend `standard` where that matters.

#### Scenario: No key on Google Cloud

- **WHEN** a BigQuery environment is deployed on Google Cloud
- **THEN** the secrets store holds no Google credential, and dlt, dbt and the MCP reach BigQuery with their hosts' runtime accounts

#### Scenario: Credential missing on another cloud

- **WHEN** `deploy --env prod` runs for a BigQuery project on AWS without `DEPLOY_GOOGLE_CREDENTIALS`
- **THEN** the command exits 3 naming the secret, and Terraform does not run

#### Scenario: Postgres on Google Cloud

- **WHEN** `bootstrap` runs for a Google Cloud environment whose warehouse is Postgres
- **THEN** no BigQuery role is created or granted

## MODIFIED Requirements

### Requirement: connection returns a typed specification

`connection` SHALL return a typed specification, kind, host, database, role or user, authentication method and, for Snowflake, account, role and warehouse and, for BigQuery, which has no host, project, location and job project, never a string.

#### Scenario: Snowflake connection

- **WHEN** `connection` is asked for `warehouse` on a Snowflake project
- **THEN** the specification carries the account, the role and the warehouse, and names External OAuth as the authentication method

#### Scenario: Unknown database name

- **WHEN** `connection` is asked for a `db` outside the three
- **THEN** the call fails naming the three allowed values

#### Scenario: BigQuery connection

- **WHEN** `connection` is asked for `warehouse` on a BigQuery project
- **THEN** the specification carries the data project, the location and the job project, and names Google's default credentials as the authentication method

### Requirement: One warehouse per deployment

A deployment SHALL serve exactly one warehouse, Postgres, Snowflake or BigQuery, chosen at `init`. A second warehouse MUST be a second deployment.

#### Scenario: Second warehouse configuration

- **WHEN** `vecten.toml` or the tfvars name two warehouse configurations
- **THEN** the deploy rejects the input and states that a second warehouse is a second deployment

### Requirement: Default read grants have one owner

When `mcp` is a component, the default group's reads on `core` and `marts` SHALL be owned by the `mcp` component's state database alone. The Snowflake module MUST NOT grant `analyst` `USAGE` or future `SELECT` on any schema, and the Postgres setup SQL that `ship` runs MUST NOT grant `analyst` `USAGE` or default privileges. The BigQuery module and the BigQuery setup script MUST NOT give any group of the pool access to a dataset. On a deployment whose Terraform state holds the earlier `analyst` grant resources, the module SHALL drop them from state without revoking them.

#### Scenario: Snowflake deployment with the MCP upgraded

- **WHEN** `deploy` runs the upgraded module for an environment whose state holds `analyst_schema` and `analyst_future`
- **THEN** the plan revokes no grant from `ANALYST`, and the state no longer holds those resources

#### Scenario: Revoke survives a later deploy

- **WHEN** the default group's `marts` grant has been revoked through the MCP and `deploy --env prod` applies the Snowflake module again
- **THEN** `ANALYST` holds no `USAGE` and no future grant on `MARTS`

#### Scenario: Postgres ship with the MCP

- **WHEN** `ship` runs the setup SQL on a Postgres deployment with `mcp` in `components`
- **THEN** no statement grants `analyst` a privilege on `core` or `marts`
