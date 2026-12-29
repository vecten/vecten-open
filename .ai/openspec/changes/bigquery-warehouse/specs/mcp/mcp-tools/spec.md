## ADDED Requirements

### Requirement: Queries on BigQuery are bounded

On BigQuery the principals SHALL hold only the rights to read granted data and to run queries. Before it runs a statement, the server SHALL ask BigQuery for a dry run, which is free, and SHALL refuse any statement whose type is not `SELECT`. `SHOW`, `DESCRIBE` and `EXPLAIN` do not exist there and SHALL be refused with a pointer to `INFORMATION_SCHEMA`.

Each query SHALL carry a limit on the bytes it may bill, from the setting `max_bytes_billed`, 10 GiB by default, which an MCP administrator can change. The documentation SHALL say that the limit is per query, that a `LIMIT` clause does not lower the bytes, and that daily quotas are a setting of BigQuery. The statement timeout SHALL be set on the job, and when the server stops waiting it SHALL cancel the job, because the job otherwise runs on. Each job SHALL carry the receipt ID as a label and in its leading comment.

Errors SHALL be mapped by the reason BigQuery gives and never by the HTTP status alone, because BigQuery reports the byte limit as a server error. A query over the byte limit SHALL NOT be tried again, and SHALL be answered with the bytes it needs, the limit, and the advice to filter on the partition column.

#### Scenario: Over the byte limit

- **WHEN** a statement would bill more than `max_bytes_billed`
- **THEN** nothing is billed, the tool names the bytes needed and the limit, the audit row's error class says that the query was too large, and the statement ran once

#### Scenario: Write that passes the parser on BigQuery

- **WHEN** a `DELETE` passes the parser
- **THEN** the server refuses it after the dry run, and no row changes even if the person was given write access by hand

#### Scenario: Timeout on BigQuery

- **WHEN** a statement runs past the statement timeout
- **THEN** the server cancels the job, the audit row's error class is timeout, and no job of that call is still running a minute later

#### Scenario: Receipt found in BigQuery

- **WHEN** an admin looks for a receipt in `INFORMATION_SCHEMA.JOBS` by its label
- **THEN** the job is found with its statement and the person's `principal_subject`

## MODIFIED Requirements

### Requirement: Warehouse sessions are read-only and time-bounded
The statement policy is a parser check, and an adopted account may hold write grants, so the warehouse SHALL enforce it too. Every warehouse session the server opens for a principal, for `sql-exec` and `query_metrics` alike, SHALL be read-only and SHALL carry a statement timeout taken from a deployment setting with a stated default. On Postgres that is `default_transaction_read_only = on` and `statement_timeout`; on Snowflake, `STATEMENT_TIMEOUT_IN_SECONDS`. BigQuery has no read-only session; "Queries on BigQuery are bounded" states what replaces it.

#### Scenario: Parser bypass reaches the warehouse
- **WHEN** a statement that writes passes the parser on Postgres
- **THEN** the warehouse rejects it because the transaction is read-only

#### Scenario: Runaway query
- **WHEN** a statement runs longer than the configured timeout
- **THEN** the warehouse cancels it and the tool returns an error with the audit row's error class set to timeout
