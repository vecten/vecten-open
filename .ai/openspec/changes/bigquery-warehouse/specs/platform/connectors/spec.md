## MODIFIED Requirements

### Requirement: Destination follows vecten.toml

The dlt destination for every source SHALL be derived from the warehouse declared in `vecten.toml`, with credentials obtained through the provider interface, so that no connector file names a warehouse or a credential.

#### Scenario: Postgres project

- **WHEN** `vecten.toml` declares `warehouse = "postgres"`
- **THEN** `connector run` loads into the Postgres warehouse the provider resolves

#### Scenario: Snowflake project

- **WHEN** `vecten.toml` declares `warehouse = "snowflake"`
- **THEN** the same connector code loads into Snowflake with no change to `connectors/`

#### Scenario: BigQuery project

- **WHEN** `vecten.toml` declares `warehouse = "bigquery"`
- **THEN** the same connector code loads into BigQuery with no change to `connectors/`, with Google's default credentials and no staging bucket
- **AND** a merge load uses `raw_<source>_staging`, and the loader creates no dataset
