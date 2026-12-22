## ADDED Requirements

### Requirement: provisioner-script on BigQuery

On BigQuery `vecten mcp provisioner-script --env <env>` SHALL print a shell script of `gcloud` commands in two parts, for a project over an existing warehouse and for one the platform builds. It SHALL generate and store no key.

- The first part is for an administrator of the Google Cloud organization. It creates the environment's workforce pool, with a session of 900 seconds, and an OIDC provider in it that trusts the deployment's issuer, checks the audience, and maps the subject and the groups.
- The second part is for an owner of the data project. It gives the pool's group `vecten` the right to run queries on the job project, and creates whatever of the MCP's role and the project bindings `bootstrap` has not. Over an existing warehouse it gives the MCP's identity its role on the datasets named, and on no other.

A second run SHALL change nothing that is right, and SHALL restore a pool, provider or role of its own name that was deleted, because Google keeps the name for 30 days. The documentation SHALL state that a Google Cloud organization is required, and that its administrator is needed for the first part only.

#### Scenario: Script for BigQuery

- **WHEN** `vecten mcp provisioner-script --env prod` runs in a BigQuery project after `init --deploy`
- **THEN** the output is a script in two labelled parts with the pool, issuer, audience and projects filled in, and nothing is added to the secrets store

#### Scenario: Pool deleted earlier

- **WHEN** the first part runs while the environment's pool is deleted and its name still reserved
- **THEN** the pool is restored and its provider set to this deployment's issuer and audience

#### Scenario: Datasets in another location

- **WHEN** the project names an existing dataset whose location is not `bigquery_location`
- **THEN** `provisioner-script` exits 4 naming the dataset and both locations

### Requirement: Commands on a BigQuery project

`warehouse_url` SHALL accept `bigquery://<project>?location=<location>`. `vecten up` SHALL start no MCP, as on Snowflake, and SHALL load into the stack's own Postgres. `vecten user add-admin` SHALL be refused, saying that administrators use their own Google login. `vecten mcp introspect` SHALL read the named datasets with the human's Google login and store no credential. `estimate` SHALL say that BigQuery's own charges depend on use and are not in the figure. After a destroy that kept the datasets, the pool and its provider SHALL stay, and `destroy` SHALL name the commands that delete them.

#### Scenario: Existing BigQuery warehouse

- **WHEN** `init --has-warehouse yes --warehouse-url 'bigquery://acme-data?location=EU'` runs
- **THEN** `vecten.toml` holds the kind, the project and the location, and no secret

#### Scenario: Locator without a location

- **WHEN** the locator names no location
- **THEN** `init` exits non-zero and names `location`

#### Scenario: Admin account on BigQuery

- **WHEN** `vecten user add-admin jane --env prod` runs on a BigQuery project
- **THEN** it exits non-zero, says that administrators use their Google login, and creates nothing

## MODIFIED Requirements

### Requirement: warehouse_url holds a locator, never a secret

`init` SHALL store only the locator part of `--warehouse-url`, kind, host, port, database and, for Snowflake, account, or, for BigQuery, project and location, in `vecten.toml`, and SHALL refuse a URL that carries a password, naming `secret set WAREHOUSE_ADMIN_PASSWORD` as the place for it.

#### Scenario: Password in the URL

- **WHEN** `init` is run with `--warehouse-url postgres://admin:secret@host/dw`
- **THEN** it exits non-zero, says the password must go through `secret set`, and renders nothing

#### Scenario: Source given for an existing warehouse

- **WHEN** `init` is run with `--has-warehouse yes` and a `--source` flag
- **THEN** `init` exits non-zero and says sources belong to the `platform` component

#### Scenario: Minimal profile on a single component

- **WHEN** `init` is run with `--components mcp --profile minimal`
- **THEN** the project renders with one VM and one Postgres instance, which is what MCP-only means under either profile
