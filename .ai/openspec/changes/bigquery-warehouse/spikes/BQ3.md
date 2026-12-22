# Can the released Airflow image run dbt for BigQuery?

On 10 December 2026, the Vecten 0.2.1 Airflow image loaded dbt-bigquery 1.12.5 on Linux arm64 and amd64 with Python 3.14.7 and dbt Core 1.12.8. The tested image was `ghcr.io/vecten/vecten-airflow@sha256:92f30bad57c0e33b1a2d2ac8e4ae46cd70408155f71983071f23a4b1743bf3ce`. A live build on BigQuery with the same versions then passed, and a table's access survived a rebuild.

## Local experiment

The test rendered Vecten's Postgres scaffold and added a BigQuery profile and a few small models. In a disposable container from the release image it then installed dbt-bigquery with every existing package held at its installed version, installed Vecten's bundled dbt package and ran `dbt parse`.

The installer added five packages. All 482 installed packages passed `uv pip check`. The first parse registered the BigQuery adapter, then stopped at `metricflow_time_spine`, the bundled model that generates a calendar of dates. Its `add_days` macro explicitly rejects BigQuery.

In the disposable container, adding this branch before the Postgres branch in `dbt_packages/vecten_convention/macros/add_days.sql` let the same parse finish. Repeating the installation and patched parse with `--platform linux/amd64` produced the same manifest counts under x86 emulation.

```jinja
{%- elif target.type == 'bigquery' -%}
    date_add({{ date_expression }}, interval {{ days }} day)
```

The fixture included a two-row CSV seed, a view, a table, an incremental merge model, a snapshot and a test for a total of 18. Including Vecten's own models and tests, the parsed manifest contained four models, ten tests, one seed, one snapshot and one operation. dbt warned that the scaffold’s `osi-paths` setting, which locates semantic model definitions, was deprecated. Listing adapters also produced a Snowflake connector warning about pyarrow 25.0.1. The installer preserved that existing version.

## Live result

On 22 December 2026 the same project built on BigQuery in the sandbox, in the EU location. This run used Python 3.14 on macOS with dbt Core 1.12.8 and dbt-bigquery 1.12.5, the versions the image takes. It did not run inside the image itself.

The build ran in Vecten's order: everything except the convention's SQL tests, then those tests.

| Step | Result |
| --- | --- |
| Seed, view, table, incremental model, snapshot and tests | Built, 12 of 12 |
| Vecten's convention tests | Passed, 6 of 6 |
| Mart after the first build | (1, 7) and (2, 11) |
| Mart after changing 11 to 13 and building again | (1, 7) and (2, 13), so the merge updated the row |
| Snapshot | Two versions of ID 2, one of them current |
| Reader's table binding after an incremental run | Kept |
| Reader's table binding after `--full-refresh` | **Kept**, on the incremental model and on the plain table; the reader could still query |

BigQuery keeps a table's access through dbt's `create or replace table`. Access given on a table does not have to be repaired after each build. Dropping a table and creating it again was not tested, and a change of partitioning or clustering makes dbt do that.

dbt's own `grants` setting was not exercised: Vecten's convention refuses a model that sets it before the build starts, on BigQuery as elsewhere.

## Changes the convention package needs

1. `add_days` needs the BigQuery branch above.
2. `convention_result` returns `select 1 as violation where 1 = 0` when nothing is wrong. BigQuery refuses a `where` without a `from`. `select * from (select 1 as violation) as v where 1 = 0` builds on BigQuery; it has not been run on Postgres or Snowflake.
3. A test that uses `having` without an aggregate or `group by` fails on BigQuery. The fixture's total test is written with a subquery for that reason.
