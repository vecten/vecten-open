## ADDED Requirements

### Requirement: The contract's names on BigQuery

BigQuery holds no users and no roles of its own. A principal SHALL be the subject of its warehouse name in the environment's workforce pool, `principal://iam.googleapis.com/locations/global/workforcePools/<pool>/subject/<name>`, and a group SHALL be the pool's group of its role name, `principalSet://iam.googleapis.com/locations/global/workforcePools/<pool>/group/<role>`. The default group SHALL be the pool's group `analyst`. Every token SHALL also carry the group `vecten`, which is reserved, holds only the right to run queries, and reads nothing. The pool SHALL belong to one environment, so that no environment's server can sign in another environment's people.

#### Scenario: Person on BigQuery

- **WHEN** Jane Doe of the group `finance` asks a question
- **THEN** BigQuery sees the subject `jane_doe` with the groups `finance` and `vecten`, and Jane needs no Google account

#### Scenario: Reserved group name

- **WHEN** an admin creates a group with the role `vecten`
- **THEN** creation is refused, naming the reserved name

#### Scenario: Server of another environment

- **WHEN** the `dev` server signs a token for `jane_doe` and offers it to `prod`'s pool
- **THEN** Google refuses the exchange

### Requirement: Provisioner scope on BigQuery

On BigQuery the provisioner SHALL be the MCP's own Google identity, holding one custom role on single datasets and no role on the project that reads or changes data. The custom role SHALL hold `bigquery.datasets.get`, `bigquery.datasets.update`, `bigquery.tables.list`, `bigquery.tables.get`, `bigquery.tables.getIamPolicy` and `bigquery.tables.setIamPolicy`, and nothing else. At startup the server SHALL ask Google which rights it holds and refuse to serve when it can read rows of a dataset it manages, create or delete a dataset, or set the project's policy. Under `minimal`, where its identity is also the loader's, it SHALL accept the loader's rights and only those.

An identity that sets access can give itself access. The documentation SHALL say that the server could grant itself read on the datasets it manages, that BigQuery's audit log would show it, and that raw datasets no connector declares access for are out of its reach.

#### Scenario: Rows out of reach

- **WHEN** the server's identity selects from a table in `marts` under `standard`
- **THEN** BigQuery refuses the query

#### Scenario: Raw dataset that is not declared

- **WHEN** the server's identity reads or sets the access of `raw_hubspot`, whose `access.groups` names no group
- **THEN** BigQuery refuses the request

#### Scenario: Provisioner with too much

- **WHEN** the server's identity holds BigQuery Data Viewer on the project and the server starts under `standard`
- **THEN** the server refuses to serve and names the right it should not hold

## MODIFIED Requirements

### Requirement: Warehouse secrets the server holds

The server SHALL hold no per-principal warehouse secret. The environment's secrets store SHALL hold, except on BigQuery, `mcp/provisioner`, on Postgres `mcp/impersonator`, and the OAuth signing key at `mcp/signing_key`, and nothing else for the `mcp` component's warehouse access. On BigQuery the server SHALL use its host's Google identity, or, on a host outside Google Cloud, the operator's `MCP_GOOGLE_CREDENTIALS_JSON`, which the operator rotates. Each other secret SHALL be rotated on a schedule.

#### Scenario: State database inspected

- **WHEN** `mcp_state` is read directly after people have been provisioned
- **THEN** it contains no password, key or token material

#### Scenario: Secrets store listed

- **WHEN** the secrets store is listed after people have been provisioned
- **THEN** no entry is named after a person

#### Scenario: Secrets on a Google Cloud host

- **WHEN** the `mcp` scope of a BigQuery environment on Google Cloud is listed
- **THEN** it holds the signing key and no warehouse credential
