# Does the metric compiler produce valid BigQuery SQL?

Not yet. On 22 December 2026, `compile(kind="bigquery")` was run on each of the 14 compiled golden cases with sqlglot 30.22.0. The SQL was re-rendered through `read_statement(kind="bigquery")`, as `QueryService.execute` does before sending it. Seven of the 14 statements are correct. BigQuery refuses the other seven.

The fault is not sqlglot's translation of model expressions. The compiler does not send its own SQL text through sqlglot. It writes double-quoted identifiers, `DATE_TRUNC('<grain>', <column>)` and the semi-additive CTEs as text in Postgres and Snowflake syntax. BigQuery's reader treats the double-quoted names as string literals.

Three changes to the compiler fix all 14 cases, checked by hand and by a dry run on BigQuery, except `%` on a `FLOAT64` column:

- quote identifiers with backticks;
- truncate time as `DATE_TRUNC(<expression>, <PART>)`, with weeks starting on Monday;
- write the NULL ordering explicitly.

No convention macro is needed for the compiler.

## Local experiment

The compiler fixture `packages/vecten-shared/tests/fixtures/compiler/osi` was compiled with `kind="bigquery"`. Product code has no BigQuery entry yet, so the test made two substitutions:

- It mapped `bigquery` to the `ANSI_SQL` expression, as the design says.
- For the proposed variant only, it imitated the three changes around the existing compiler.

Parameter types follow the Python type of each value: `bool` → `BOOL`, `int` → `INT64`, `float` → `FLOAT64`, `str` → `STRING`. Each proposed statement came out unchanged from a second pass through `read_statement`, so golden files written from them would be stable.

Every verdict below comes from comparing the output by hand with the GoogleSQL reference (date functions, operators, conversion rules, query syntax) as published on 22 December 2026.

## Verdicts

The **current** column judges the SQL that the compiler and `read_statement` produce today. The **proposed** column judges the SQL after the three compiler changes.

| Case | Current | Why | Proposed |
| --- | --- | --- | --- |
| `default_time_dimension` | wrong | `DATE_TRUNC('week', ORDER_DATE)`: BigQuery takes the value first and the part second. The reader also misread the column as the date part, which is why it is uppercased. This fails. | `DATE_TRUNC(order_date, ISOWEEK)`: correct |
| `dialect_expression` | correct | Only the `ANSI_SQL` expression and aliases. The reader turned each double-quoted alias into a backtick one. | correct |
| `empty_in` | correct | `WHERE (FALSE)` | correct |
| `full_request` | wrong | Truncation as above, which fails. The query also has `ORDER BY 'total_revenue' DESC`, which sorts by a constant string and therefore does not sort at all. | correct; `DESC NULLS FIRST` |
| `identifier_rewrite` | correct | | correct |
| `limit_above_cap` | correct | | correct |
| `modulo_metric` | correct | sqlglot writes `%` as `MOD(amount, 100)`, because BigQuery has no `%` operator. `MOD` has no `FLOAT64` signature, so a `FLOAT64` amount fails; see the model guidance below. | correct |
| `operators` | correct | Thirteen typed `?` parameters. `NOT x IS NULL` is the reader's spelling of `x IS NOT NULL`. | correct |
| `ratio` | wrong | Truncation as above, which fails. The division itself is correct, since `/` on `INT64` returns `FLOAT64` and on `NUMERIC` returns `NUMERIC`. | correct |
| `semi_additive_first` | wrong | The reader turns `"_rank_…"` into the string `'_rank_…'`. `'…' = 1` compares a string with an integer and has no matching signature, and `n.'balance_month'` is a syntax error. This fails. | correct |
| `semi_additive_last` | wrong | As in `semi_additive_first`, which fails. In addition, `PARTITION BY 'region'` would partition by a constant. | correct; `ASC NULLS LAST` |
| `subquery_source` | wrong | Truncation as above, which fails. | correct |
| `time_range_without_grain` | correct | The `STRING` bounds are coerced to the column's type. GoogleSQL coerces a `STRING` query parameter to `DATE`, `DATETIME`, `TIME` and `TIMESTAMP`. | correct |
| `two_metrics` | wrong | `ORDER BY 'status' ASC` sorts by a constant, which BigQuery refuses. | correct; `ASC NULLS LAST` |

The eleven refusal goldens have no SQL to run. Their `skeleton`, the starting SQL a refusal gives the agent, is written with the same double quotes, for example `AS "orders" … ON "orders"."customer_email" = …`, so it is wrong on BigQuery as well. The quoting change fixes it too.

The TPC-DS goldens under `packages/vecten-shared/tests/fixtures/tpcds` are excluded. Their model contains Snowflake expressions only, and its source is a Snowflake account path.

## The compiler changes (PR B6)

1. **Identifiers.** `compiler.quoted` becomes dialect-aware: backticks on BigQuery, with a backtick or backslash in the name escaped by a backslash. Double quotes stay on Postgres and Snowflake.

2. **Truncation.** The two f-strings that write `DATE_TRUNC('{grain}', …)` call one function per kind. On BigQuery it returns `DATE_TRUNC(<expression>, <PART>)`, with `week` mapped to `ISOWEEK`. BigQuery's `WEEK` means `WEEK(SUNDAY)`, while Postgres's `date_trunc('week')` and Snowflake's default week start on Monday.

   BigQuery's `DATE_TRUNC` accepts `DATE`, `DATETIME` and `TIMESTAMP`, and returns the type of its first argument, so one form serves every column type. A `TIMESTAMP` is truncated in UTC unless a time zone is given.

   `TIMESTAMP_TRUNC` must not be used. It is what sqlglot writes when it translates Postgres's `date_trunc`, but a `DATE` converts implicitly only to `DATETIME`, so `TIMESTAMP_TRUNC` on a `DATE` column has no matching signature.

   The type of the output column will differ between warehouses:
   - on a `DATE` column, BigQuery returns `DATE`;
   - Postgres returns a timestamp with time zone;
   - Snowflake returns `DATE`.

3. **NULL ordering.** BigQuery puts NULLs first when ascending and last when descending. Postgres and Snowflake do the opposite. On BigQuery the compiler writes `NULLS LAST` after `ASC` and `NULLS FIRST` after `DESC` in the final `ORDER BY`, so that a `LIMIT` keeps the same rows on all three warehouses.

   The `ROW_NUMBER` window in the semi-additive rollup can stay as it is. Its partition already includes the truncated time column, so a partition either contains no NULL time or contains only NULL times. The order of NULLs inside a partition therefore cannot change which row ranks first.

The re-render makes some other changes; all are valid on BigQuery:

- When the query has an `ORDER BY`, `read_statement` rewrites `GROUP BY UPPER(country_code), DATE_TRUNC(…)` to `` GROUP BY `country`, `order_date` ``. BigQuery documents that a `SELECT` alias overrides a `FROM` column of the same name in `GROUP BY`, so this still groups by the truncated date.
- `IS NOT DISTINCT FROM`, a CTE name that starts with an underscore, `SELECT *, ROW_NUMBER() …`, `LIMIT` and `?` positional parameters are all GoogleSQL.

The golden test for BigQuery should compare the re-rendered statement, which is what runs. It should also fail when the parsed tree contains a string literal that the compiler did not put there, so that a double-quoted identifier cannot become a string unnoticed.

## Typed parameters

The `(value, bigquery_type)` pairs that PR B6 plans cover every golden. Time bounds are sent as `STRING` and left to BigQuery's coercion of query parameters. That works when the text is valid for the column's type; the exception is below.

Two cases are not covered:

- The compiler accepts any ISO timestamp as a bound. A bound with a time of day, such as `2026-01-01T10:00:00`, against a `DATE` column passes a dry run and fails when run ([BQ5](BQ5.md)), whereas Postgres would compare it. The compiler must convert the bound first.
- A filter value of `None` has no BigQuery type. Untyped, it is refused; typed, `= NULL` is never true. The compiler should refuse `None` for every operator except `is null`.

## Model expressions on BigQuery

These findings are outside the golden cases. They matter because BigQuery compiles the `ANSI_SQL` expression and the OSI dialect enum has no BigQuery value, so a model author has no BigQuery-specific override. Running every function on the expression allow-list through sqlglot's BigQuery generator found:

- `PERCENTILE_CONT(…) WITHIN GROUP (ORDER BY …)` and `PERCENTILE_DISC` pass through unchanged. BigQuery has only the window form, with `OVER`, so a metric written this way fails.
- `EXTRACT(DOW …)` and `EXTRACT(EPOCH …)` pass through unchanged, and BigQuery has neither part; its names are `DAYOFWEEK`, which counts Sunday as 1, and `UNIX_SECONDS`. `EXTRACT(WEEK …)` counts weeks from Sunday.
- In an expression, `DATE_TRUNC('week', d)` becomes `DATE_TRUNC(d, WEEK)`, a Sunday week.
- `CAST(x AS TIMESTAMP)` becomes `CAST(x AS DATETIME)`, and `CAST(x AS DECIMAL(10, 2))` loses its precision and scale.
- `MOD` has no `FLOAT64` signature, so `amount % 100` fails on a `FLOAT64` column.
- `ILIKE`, `TRY_CAST`, `COUNT_IF`, `::int` and `CAST(… AS VARCHAR)` translate correctly.

For PR B6, `validate.py` should refuse `PERCENTILE_* WITHIN GROUP` and the `EXTRACT` parts BigQuery lacks when the warehouse is BigQuery. The model skill should say that weeks in an expression need `ISOWEEK` semantics and that `%` needs an integer or `NUMERIC` column.

## Convention macros on BigQuery

Package `packages/vecten-platform/src/vecten_platform/dbt_packages/vecten_convention`:

- **`add_days`** rejects BigQuery outright. BQ3 found this, and its branch `date_add(<date>, interval <days> day)` lets the time spine parse. `INTERVAL n DAY` with a column expression is valid in `DATE_ADD`.

- **`convention_result`** in `convention_helpers.sql` does not reject BigQuery, but its output does not run there. When there are no violations it emits `select 1 as violation where 1 = 0`, and BigQuery refuses a `WHERE` in a query without `FROM` with the error "Query without FROM clause cannot have a WHERE clause". So all five convention tests would error on BigQuery even on a clean project.

  BQ3's `dbt parse` could not see this, because parsing executes no SQL. The replacement `select * from (select 1 as violation) as v where 1 = 0` runs on BigQuery.

- **`convention_grant_violations`** has a Snowflake-only `copy_grants` check and no BigQuery counterpart. None is needed: a table's access survives a rebuild ([BQ3](BQ3.md)). It does not reject BigQuery.

- **`normalize_domain`, `normalize_email`, `generate_schema_name` and the `metricflow_time_spine` model** are valid GoogleSQL. BigQuery's `REGEXP_REPLACE` replaces every match, whereas Postgres without the `g` flag replaces only the first. The three patterns are anchored, or run to the end of the string, so the result is the same.

## Design statements this spike contradicts

- *"`compiler.py` already hands the kind to sqlglot as the dialect."* That holds only for model expressions and sources. The compiler's own SQL text is written for Postgres and Snowflake. Seven of 14 goldens are wrong on BigQuery, and `two_metrics` fails because `read_statement` turns double-quoted names into strings.

- *"sqlglot gets some things wrong for BigQuery: integer division, `date_trunc` on a DATE column, the week's first day."*
  - Integer division is not a problem on this path. An `ANSI_SQL` `/` renders as `/`, and BigQuery's `/` never truncates.
  - The `date_trunc` and week problems are real, but they come from the compiler's own `DATE_TRUNC` text, not from sqlglot. Where sqlglot does translate `date_trunc`, it chooses `TIMESTAMP_TRUNC`, which is wrong for `DATE` columns.

- The design does not mention two-part names. A source such as `marts.orders` resolves in the project the job runs in. The design allows a separate `bigquery_job_project`, and the job setting `defaultDataset` "does not alter behavior of unqualified dataset names". So when the job project and the data project differ, either `source_sql` on BigQuery must qualify a two-part source with the data project, giving `` `<data project>`.marts.orders ``, or the job project must equal the data project. This was not tested: the sandbox has one project.

## Dry run result

On 22 December 2026, all 28 statements and a few probes were dry-run in the sandbox project at location `EU`, against one dataset with dates and `NUMERIC` and one with `TIMESTAMP` and `FLOAT64`. There were 68 checks, none unexpected.

- Every proposed statement passes on both fixture datasets, except `modulo_metric` on the `FLOAT64` one ("No matching signature for function MOD"), as predicted.
- All seven current statements marked wrong are refused. `two_metrics` fails too, with "Cannot ORDER BY literal values".
- The convention tests' `WHERE` without `FROM` is refused, and the portable form passes.
- A `STRING` bound with a time of day passes the dry run against both `DATE` and `TIMESTAMP` columns. A dry run does not evaluate parameter values, so the known-answer test must still cover it.

A dry run checks only that a statement compiles. The known-answer test still has to show that the numbers are right.
