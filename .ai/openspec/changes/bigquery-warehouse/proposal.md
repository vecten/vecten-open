## Why

Teams whose data is in BigQuery cannot use Vecten Open: the warehouse is Postgres or Snowflake. Release 0.3.0 adds BigQuery, for a warehouse Vecten builds and for one a team already has.

## What Changes

- `warehouse = "bigquery"` becomes a valid answer. dlt loads into it, dbt models in it, and the MCP answers questions from it.
- Each person queries as themselves, without a Google account. BigQuery decides what each may read, and its job history names them.
- `vecten user`, `vecten group` and `vecten grant` manage access, as on the other warehouses.
- Each question has a limit on the bytes it may bill, 10 GiB by default.
- The MCP manages access on a connector's raw dataset only when the connector names a group that may read it.

A Google Cloud organization is required, and its administrator runs one script once. BigQuery is release-tested with hosts on [Google Cloud](../gcp-support/tasks.md). On AWS, Azure and Scaleway it runs with a Google credential the operator supplies, covered by unit, render and plan tests.

## Impact

Read the [design](design.md) first, then the requirements under `specs/` and the [tasks](tasks.md). Each choice cites an experiment in `spikes/`. All four packages change, and `terraform/bigquery` is new. Postgres and Snowflake behave as before.
