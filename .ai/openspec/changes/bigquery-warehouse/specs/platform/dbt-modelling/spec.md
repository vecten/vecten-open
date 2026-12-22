## ADDED Requirements

### Requirement: Local build on BigQuery

No emulator builds the project, so on a BigQuery project `vecten dbt-build-local` SHALL build in real datasets of the environment's data project, named `dev_<user>_<dataset>`, under the developer's own Google login. The tables SHALL expire after a day, the datasets SHALL carry the environment's labels, and they SHALL be removed after the build. It SHALL never write to a dataset of the convention. Without a Google login it SHALL exit 3 naming the login command, and it SHALL say before it starts that BigQuery bills the queries.

#### Scenario: Local build on BigQuery

- **WHEN** `dbt-build-local` runs in a BigQuery project with the developer signed in to Google
- **THEN** the project builds and tests in `dev_<user>_` datasets, `osi/datasets.json` names the marts as they are named when deployed, and the datasets are gone afterwards

#### Scenario: No Google login

- **WHEN** `dbt-build-local` runs in a BigQuery project with no Google login
- **THEN** it exits 3 naming the login command, and `osi/datasets.json` is not rewritten

#### Scenario: Interrupted local build

- **WHEN** a local build is stopped before it removes its datasets
- **THEN** their tables expire within a day, and the next local build of the same developer replaces them

## MODIFIED Requirements

### Requirement: Adapter follows the warehouse choice

The rendered dbt project SHALL use dbt-core with the Postgres adapter when the warehouse is Postgres the Snowflake adapter when the warehouse is Snowflake and the BigQuery adapter when the warehouse is BigQuery, with a profile that the CLI supplies so the user never writes one by hand.

#### Scenario: Postgres project

- **WHEN** a project is rendered with `warehouse=postgres`
- **THEN** `vecten dbt debug` connects through the Postgres adapter with the provider's connection string

#### Scenario: Snowflake project

- **WHEN** a project is rendered with `warehouse=snowflake` and deployed to `prod`
- **THEN** `vecten dbt --env prod debug` connects through the Snowflake adapter

#### Scenario: BigQuery project

- **WHEN** a project is rendered with `warehouse=bigquery` and deployed
- **THEN** the dbt DAG connects through the BigQuery adapter with Google's default credentials, and the profile holds no key

### Requirement: Dialect-neutral project

The rendered dbt project SHALL build on Postgres, Snowflake and BigQuery from the same model code. Constructs of one warehouse MUST NOT appear in rendered models or macros.

#### Scenario: Same models on both adapters

- **WHEN** the fixture project is built on Postgres, on Snowflake and on BigQuery
- **THEN** every build succeeds with identical model names and schemas

### Requirement: Credential-free local build

`vecten dbt-build-local` SHALL build and test the whole project with no warehouse credentials: against a disposable Postgres container for Postgres projects, and against a Snowflake emulation on DuckDB for Snowflake projects. A BigQuery project is the exception that "Local build on BigQuery" states. dbt SHALL build against an empty Ossie directory, because `osi/datasets.json` is the build's output and not its input, in a database named after `[warehouse] database` (`warehouse` when unset) so the generated sources match the build. After a green build it SHALL run the shared generator, rewrite `osi/datasets.json` from the manifest and catalog, and check the root `osi/` with `dbt parse`, failing and naming the document dbt cannot parse. The disposable environment SHALL be removed afterwards, and the result SHALL be written as a record under `.vecten/` for `next` to read. The emulation has one warehouse and no dynamic tables, so it SHALL build a `dynamic_table` model as a table of the same name and ignore a model's `snowflake_warehouse`; the build Airflow runs on Snowflake is unaffected.

#### Scenario: Postgres project on a laptop

- **WHEN** `dbt-build-local` is run in a Postgres project with Docker and no credentials
- **THEN** a temporary Postgres container is started, the project builds and tests, and the container is removed

#### Scenario: Snowflake project without an account

- **WHEN** `dbt-build-local` is run in a Snowflake project with no Snowflake credentials
- **THEN** the project builds and tests against the DuckDB-backed emulation

#### Scenario: Dynamic table on its own warehouse

- **WHEN** a Snowflake mart is materialized as `dynamic_table` with `target_lag` and `snowflake_warehouse` set, and `dbt-build-local` is run
- **THEN** the emulation builds and tests the mart as a table and the build passes
- **AND** `osi/datasets.json` names the mart as it is named on Snowflake

#### Scenario: Convention test failure

- **WHEN** `dbt-build-local` runs and a convention test fails
- **THEN** the command exits non-zero and the failing test and model are named in the output
- **AND** `osi/datasets.json` is not rewritten

#### Scenario: Renamed mart after its metric is edited

- **WHEN** a mart is renamed and the metric that used it is edited in `osi/metrics.json` first
- **THEN** `dbt-build-local` passes and `osi/datasets.json` names the new mart and not the old one

#### Scenario: Description change reaches the datasets file

- **WHEN** a mart column's description is changed in `schema.yml` and `dbt-build-local` passes
- **THEN** `osi/datasets.json` carries the new description on that field
- **AND** `osi/metrics.json` is unchanged

### Requirement: dbt against a deployed environment

`vecten dbt --env <env> <args>` SHALL run dbt against the environment's own Snowflake warehouse as its `LOADER` service user, signing in with `SNOWFLAKE_LOADER_PRIVATE_KEY` read from that environment's secrets store with the human's cloud login, in the database and warehouse `snowflake_names` gives for the environment, with the profile's `local` target, as the dbt DAG does. The credential SHALL reach dbt through the process environment only, also under a `DBT_ENV_SECRET_` variable so dbt scrubs it from what it logs and prints, and SHALL NOT be written to `profiles.yml`, any other file, or vecten's output. On a BigQuery project it SHALL run as the human's own Google login against the environment's data project, reading no secret, and BigQuery decides what that login may do. On a Postgres project it SHALL refuse with exit 4 before any cloud call, because a deployed Postgres warehouse sits on the deployment's private network. A project without deploy answers SHALL be refused with exit 4.

#### Scenario: Debug against prod

- **WHEN** `vecten dbt --env prod debug` runs in a deployed Snowflake project
- **THEN** dbt connects as `LOADER` to the `prod` account's database and `<PROJECT>_PROD_WH`, and no file in the project holds the private key

#### Scenario: Any command on another environment

- **WHEN** `vecten dbt --env staging build --select marts` runs
- **THEN** dbt builds the selection in the `staging` environment's warehouse and `vecten` exits with dbt's code

#### Scenario: Postgres project

- **WHEN** `vecten dbt --env prod compile` runs in a Postgres project
- **THEN** it exits 4 naming the private network, reads no secret and runs no dbt

#### Scenario: BigQuery project from the laptop

- **WHEN** `vecten dbt --env prod debug` runs in a deployed BigQuery project with the human signed in to Google
- **THEN** dbt connects to `prod`'s data project and location as that login, and no secret is read
