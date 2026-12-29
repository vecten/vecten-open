# Can the BigQuery emulator stand in for BigQuery?

No. On 22 December 2026, goccy/bigquery-emulator 0.8.1, the latest release (13 June 2026), started natively on Linux arm64 and amd64, and both dbt-bigquery and dlt could be pointed at it without changing either library. Neither the scaffold project's build nor a dlt load completed on either architecture. The failures were identical on both, so they come from the emulator's behaviour, not from the platform. Spike BQ7 fails its pass condition.

The tested emulator image was `ghcr.io/goccy/bigquery-emulator:0.8.1`, index digest `sha256:f4e428d265a93dc5ce36c294e1c584c7c9b384117d47ab8ddbb63d8d50b7f393`, which carries native `linux/arm64` and `linux/amd64` images. dbt and dlt ran in the Vecten 0.2.1 Airflow image used by [spike BQ3](BQ3.md), `ghcr.io/vecten/vecten-airflow@sha256:92f30bad57c0e33b1a2d2ac8e4ae46cd70408155f71983071f23a4b1743bf3ce`: Python 3.14.7, dbt Core 1.12.8, dbt-bigquery 1.12.5, dlt 1.31.0 (the version `uv.lock` resolves) and google-cloud-bigquery 3.45.0.

## Pointing the clients at the emulator

- **dbt-bigquery** has an `api_endpoint` profile field that it passes to the BigQuery client as `ClientOptions(api_endpoint=...)`. With `method: oauth-secrets` and only a `token`, the client sends that token as a bearer token and never calls Google's token endpoint; the emulator accepts any token. The test's profile used both, and `dbt debug` reported "Connection test: OK connection ok" on both architectures.
- **dlt** builds `bigquery.Client(project, credentials, location)` with no client options, so its endpoint can only come from the `BIGQUERY_EMULATOR_HOST` environment variable, which google-cloud-bigquery reads when a client is created. dlt accepts a `google.oauth2.credentials.Credentials(token=...)` object as its credentials and treats it as resolved when a token is present. The test used both.
- The Python client itself takes `client_options=ClientOptions(api_endpoint=...)` with `AnonymousCredentials()`.

None of these needed a change to dbt-bigquery, dlt or the emulator.

## Local experiment

The rendered scaffold project of [BQ3](BQ3.md) ran in the release image, on one Docker network with the emulator. The steps were:

1. `dbt build` as it stands.
2. A probe of the Python client: the statement type of each kind of statement, and an upload.
3. `dbt build` again, with the datasets created through the API first.
4. A dlt append and merge, with and without `RESTORE_FROM_DESTINATION`.

The upload check used a second emulator started with `--host` set to its network name. Everything was repeated with `--platform linux/amd64`.

The installer added the same five packages as in BQ3; `dlt[bigquery]` added nothing, because the image already holds google-cloud-bigquery and the rest of that extra. All 482 packages passed `uv pip check` on both architectures.

## Results

| Step | arm64 | amd64 |
|---|---|---|
| Emulator image runs natively and listens on 9050 | Pass | Pass |
| `dbt parse` with the `add_days` branch | Pass | Pass |
| `dbt debug` connection test | Pass | Pass |
| `dbt build`, step 1: schema creation | Fail: `'NoneType' object has no attribute 'path'` | Same |
| `dbt build`, step 3: datasets made through the API first | Fail: no node had started after 45 minutes (arm64) and 42 minutes (amd64); the run kept retrying `routines.list` | Same |
| dbt seed, view, table, incremental merge, snapshot, tests | Not reached | Not reached |
| dlt append | Fail after 40 minutes: `PipelineStepFailed` at `step=sync`, `RetryError: Timeout of 2400.0s exceeded, last exception: 400 ... Table not found: ...._dlt_pipeline_state`; with state restore off, the same at `step=load` on `._dlt_version` | Same (state restore on) |
| dlt merge | Fail: stopped on the same `_dlt_pipeline_state` and `_dlt_version` queries; stopped by hand before the 40-minute retry ran out | Same |

### Why dbt fails

1. **Every statement is reported as a SELECT.** After `create schema if not exists`, the emulator reports the job's `statementType` as `SELECT` with no destination table. dbt-bigquery describes a finished SELECT job by calling `client.get_table(query_job.destination)`, and with no destination that raises `'NoneType' object has no attribute 'path'`. The probe shows the same report for `create or replace table ... as select`, `create or replace view`, `insert` and a transaction script. Every DDL and DML statement dbt sends goes through this code, so seeds, views, tables, incremental models and snapshots would all stop at their first statement. Getting past this needs a change to the adapter or the emulator.
2. **`create schema` succeeds and creates nothing.** The dataset does not appear in the dataset list afterwards, and a following `create table` fails with "dataset ... is not found". dbt therefore cannot create the scaffold's `staging`, `core`, `marts` and `snapshots` datasets; the test created them through the datasets API for step 3.
3. **`routines.list` is unsupported.** dbt-bigquery 1.12.5 lists routines next to tables for every dataset while it fills its relation cache. The emulator answers `500 unsupported bigquery.routines.list`; dbt handles only 403 and 404 there, and the client retries any 500. In step 3 the build stayed in that loop: the arm64 emulator logged 141 `routines.list` calls, and no node had started when the run was stopped after 45 minutes. The amd64 run logged 113 calls in 42 minutes.
4. **MERGE accepts only a table as its source.** `merge into ... using (select ...) as s ...` fails with `MERGE: source must be a single-table reference, got *googlesql.ResolvedProjectScan`. dbt-bigquery's incremental merge always wraps its source in parentheses, so `mart_bq3` would fail here even past items 1 to 3.
5. **`INFORMATION_SCHEMA.OBJECT_PRIVILEGES` does not exist.** dbt's grants on BigQuery read that view, so models with `grants` config, which the BigQuery plan relies on, cannot run. `INFORMATION_SCHEMA.TABLES` works.

### Why dlt fails

1. **A query on a missing table returns 400 or 500, not 404.** On its first run, dlt asks the destination for its stored state (`_dlt_pipeline_state`) and then for its stored schema (`_dlt_version`). BigQuery answers a query on a table that does not exist with `404 notFound`, which dlt reads as "nothing stored yet". The emulator answers `failed to analyze: Table not found ...` with reason `jobInternalError`: as HTTP 400 on the `jobs.query` path dlt uses, and as HTTP 500 on the `jobs.insert` path the probe uses. dlt does not read that reason as a missing table and classifies the error as transient, and the client's job retry keeps re-sending the query for its 2400-second deadline, then raises `RetryError`. With state restore on, the run stays on the `_dlt_pipeline_state` query; with `RESTORE_FROM_DESTINATION=false`, it stays on the `_dlt_version` query instead. Neither run reaches table creation. The merge pipeline then sent the same first-run queries; those runs were stopped before their retry deadline. `get_table` on a missing table does return 404, so only the query path is affected.
2. **Uploads point back at the emulator's bind address.** dlt appends by uploading newline-delimited JSON. By default the emulator returns a resumable-upload URL on `http://0.0.0.0:9050`, which a client in another container cannot reach (`ConnectionError: HTTPConnectionPool(host='0.0.0.0', port=9050)`). Starting the emulator with `--host=<its network name>` makes it listen on, and advertise, an address other containers can reach. With `--host=bq7-emu2`, the probe's upload loaded both rows on both architectures. A dlt run against that emulator still stopped at item 1 within the first 15 seconds, so upload is not the blocking problem.
3. **Creating a dataset that exists returns 500, not 409.** The client's `exists_ok=True` only absorbs a 409, so a second run retries the create.

The transaction script in the probe (`begin transaction; delete ...; commit transaction;`) did delete its row. Transactions are therefore not what stops dlt's merge, contrary to the design's "Local development" paragraph. The missing-table error stops it first, so dlt's merge SQL itself was never sent to the emulator.

## Verdict

BQ7 fails on both architectures: the emulator starts, but the scaffold project does not build unmodified and neither dlt append nor dlt merge completes. The first decisive failures are the SELECT statement type for every statement (dbt) and the non-404 answer to a query on a missing table (dlt). Both come from the emulator and would need emulator changes, which this spike does not pursue.

For the plan's "Testing plan", the Docker row stays "The known-answer fixture on Postgres" and gets no emulator test. Decision 5's fallback holds: `vecten dbt-build-local` on a BigQuery project builds into per-developer datasets in the environment's own project. The design's "Local development" paragraph can name the confirmed gaps (statement types, `create schema`, `routines.list`, subquery MERGE, `OBJECT_PRIVILEGES`, no 404 for queries on missing tables) in place of "lacks the transactions dlt's merge uses". An emulator test is worth another look only when a release reports statement types and destinations correctly, supports `routines.list` and returns 404 for queries on missing tables.
