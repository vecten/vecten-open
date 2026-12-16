## ADDED Requirements

### Requirement: Query results state the row limit they ran under

A `sql-exec` or compiled `query_metrics` response SHALL carry `row_limit`, the limit of the
statement as executed after the row cap clamped it (the row cap for a statement with no
`LIMIT` and for `EXPLAIN`), and `limit_reached`, true when the rows returned equal
`row_limit`. The SQL sent and its receipt hash SHALL be the same as without these keys.

#### Scenario: Result cut at the cap

- **WHEN** the row cap is 1,000 and a statement without `LIMIT` returns 1,000 rows
- **THEN** the response carries `row_limit: 1000` and `limit_reached: true`

#### Scenario: Smaller result

- **WHEN** a `query_metrics` request with `limit` 500 returns 12 rows
- **THEN** the response carries `row_limit: 500` and `limit_reached: false`
