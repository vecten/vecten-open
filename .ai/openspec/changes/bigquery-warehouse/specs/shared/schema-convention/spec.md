## ADDED Requirements

### Requirement: Modelled relations on BigQuery are readable by themselves

A BigQuery view reads with the rights of the person who queries it, so a person who may read a view but not the tables behind it is refused. On BigQuery a convention test SHALL therefore fail the build when a model in `core`, `marts`, `core_<area>` or `marts_<area>` is materialized as a view, naming the model. `staging` models MAY be views; when an admin grants a `staging` dataset to a group, the answer SHALL say that its views also need access to the raw datasets they read.

#### Scenario: View in marts on BigQuery

- **WHEN** a mart is configured with `materialized: view` and the project builds on BigQuery
- **THEN** the build fails naming the mart and `table` as the materialization to use

#### Scenario: The same mart on Postgres

- **WHEN** the same project builds on Postgres
- **THEN** the build passes

#### Scenario: Mart without core

- **WHEN** a group holds `marts` and not `core`, and a member queries a mart
- **THEN** the query succeeds

## MODIFIED Requirements

### Requirement: Schema names

Models SHALL land in schemas named `raw_<source>`, `staging`, `snapshots`, `core` and `marts`, or in the schemas of a restricted area declared in `vecten.toml`, `core_<area>` and `marts_<area>`, plus `staging_<area>` and `snapshots_<area>` for an area with restricted source layers enabled, where `<area>` matches `[a-z][a-z0-9]*`. These names SHALL be the same on Postgres, Snowflake and BigQuery, where a schema is a dataset, independent of the profile's target schema.

#### Scenario: Schema names on Postgres

- **WHEN** a project builds against Postgres with a HubSpot source
- **THEN** raw tables are in `raw_hubspot` and models are in `staging`, `snapshots`, `core` and `marts`

#### Scenario: Schema names on Snowflake

- **WHEN** the same project builds against Snowflake
- **THEN** the schemas carry the same names with no target-schema prefix

#### Scenario: Area schemas

- **WHEN** `vecten.toml` declares `[areas.finance]` and models are configured with `+schema: marts_finance` and `+schema: core_finance`
- **THEN** they build into `marts_finance` and `core_finance` on every warehouse

#### Scenario: Schema names on BigQuery

- **WHEN** the same project builds against BigQuery
- **THEN** the datasets of the environment's data project carry the same names in lower case

### Requirement: Dialect-neutral identity macros

The project SHALL ship the identity macros `normalize_domain` and `normalize_email`, and each SHALL produce the same result for the same input on Postgres, Snowflake and BigQuery.

#### Scenario: Same input on both warehouses

- **WHEN** `normalize_email` is applied to ` John.Doe@Example.COM ` on Postgres, on Snowflake and on BigQuery
- **THEN** each returns `john.doe@example.com`
