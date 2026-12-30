## MODIFIED Requirements

### Requirement: Dialect selection per expression
For each field and metric expression the loader SHALL use the `SNOWFLAKE` dialect entry on a Snowflake deployment when present, otherwise the `ANSI_SQL` entry transpiled to the deployment's dialect; Postgres and BigQuery deployments always use `ANSI_SQL`, since the model format has no BigQuery entry. On BigQuery an expression that BigQuery cannot run, such as `PERCENTILE_CONT … WITHIN GROUP` or `EXTRACT(DOW …)`, SHALL be a model error that names the construct. An expression with neither MUST be a model error.

#### Scenario: ANSI fallback
- **WHEN** a field has only an `ANSI_SQL` expression on a Snowflake deployment
- **THEN** the loaded expression is the ANSI expression transpiled to Snowflake

#### Scenario: No usable dialect
- **WHEN** a field has only an `MDX` expression on a Postgres deployment
- **THEN** the load reports a model error naming the field and the reason `dialect_missing`

#### Scenario: Expression BigQuery lacks

- **WHEN** a metric uses `PERCENTILE_CONT(0.5) WITHIN GROUP (ORDER BY amount)` on a BigQuery deployment
- **THEN** the load reports a model error naming the metric and the construct

### Requirement: Sources name the project's database
A dataset `source` whose database part is the project's database name, `[warehouse] database` or the project name, SHALL be read on Snowflake as the environment's database whenever the server checks the source, compiles SQL against it or grants on it, so one commit of `osi/` serves every environment. On BigQuery the same SHALL hold with the environment's `bigquery_project`, and a source without a database part SHALL be read in that project and not in the one the job runs in. A source naming any other database SHALL be read as written. `describe` SHALL show the source with the environment's database.

#### Scenario: Same model in two environments of one account
- **WHEN** `osi/datasets.json` names the source `ACME.MARTS.ORDERS` and is shipped to `dev` and `prod` of a project whose environments share an account
- **THEN** `dev`'s server checks, queries and grants `ACME_DEV.MARTS.ORDERS`, and `prod`'s `ACME_PROD.MARTS.ORDERS`

#### Scenario: Fixed names
- **WHEN** the same model is shipped to an environment with fixed names
- **THEN** the server reads `ACME.MARTS.ORDERS` as written

#### Scenario: Separate job project on BigQuery

- **WHEN** `bigquery_job_project` differs from `bigquery_project` and a source reads `marts.orders`
- **THEN** the server checks, queries and grants `marts.orders` in the data project
