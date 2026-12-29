## ADDED Requirements

### Requirement: Compiled SQL on BigQuery

On a BigQuery deployment the compiler SHALL write its own SQL in BigQuery's dialect: identifiers in backticks, a time grain as `DATE_TRUNC(<expression>, <PART>)` with weeks starting on Monday, and the order of NULLs written out so that a limit keeps the same rows as on Postgres and Snowflake. Values SHALL be bound as typed positional parameters. A time bound SHALL be converted to the column's type before it is bound, because BigQuery refuses a time of day against a `DATE` column only when the query runs. A NULL value SHALL be refused for every operator other than the NULL checks. The SQL a refusal offers as a starting point SHALL be written in the same dialect.

#### Scenario: Same answer on each warehouse

- **WHEN** the known-answer fixture is loaded, modelled and asked for each of its metrics on Postgres and on BigQuery
- **THEN** each total equals the one checked by hand

#### Scenario: Week grain on BigQuery

- **WHEN** a metric is asked by week on BigQuery
- **THEN** each week starts on Monday, as on Postgres

#### Scenario: Time of day against a date column

- **WHEN** a time range starts at `2026-01-01T10:00:00` and the time dimension is a `DATE` column
- **THEN** the query runs on BigQuery and returns the rows Postgres returns

#### Scenario: Every compiled case is valid

- **WHEN** the compiler's golden statements for BigQuery are sent to BigQuery as dry runs
- **THEN** each is accepted, and none holds a string literal that the compiler did not put there
