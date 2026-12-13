# Design

## Context

A compiled `query_metrics` body today holds `resolution`, `rows`, `columns`, `sql`,
`sql_template`, `parameters`, `model`, `datasets`, `definitions`, `operations`,
`further_aggregation`, `receipt`, `tables` and `referenced_columns`. The answer card reads it
from `structuredContent`, which `answer_panels.with_structured_body` parses from the text
block, so anything added to the text body reaches the card and the model alike. The receipt
hashes only the SQL sent with its values bound (`sql_sha256`), and `verify_receipt` recompiles
the request and compares that hash; neither reads the rest of the body.

## Decisions

### Where each value is decided

- The **compiler** (pure, `vecten-shared`) knows the time column, its grain and the output
  columns, and holds the model: it adds `time` (`column`, `grain`) and `column_info`, and a
  refusal's `message`.
- The **executor** (`QueryService.execute`) knows the statement it actually ran, after the
  statement policy clamped its `LIMIT` to the row cap: it adds `row_limit` and
  `limit_reached`. Both `query_metrics` and `sql-exec` run through it, so both get them.
- The **tool** (`query_metrics`) holds the rows and the request's receipt: it adds
  `time.as_of` and `time.partial_periods`, computed by a pure function from the rows, the
  grain, the request's `start` and `end`, and the as-of instant.

### The as-of instant is the receipt's issue time

The audit stamps every call with a receipt whose `issued_at` is read from the clock when the
call starts, before the query runs. That is the edge where the clock is already read, and it
is the honest instant: the warehouse cannot hold data from after it. `time.as_of` is that
instant as an ISO 8601 UTC timestamp. The partial-period function takes it as a value and
reads no clock.

### A period is partial when it is not wholly inside what the answer covers

A period starts at the truncated value in the row and ends one grain later (7 days for a
week, whatever weekday it starts on, so a Snowflake account with `WEEK_START = 7` is handled
too). It is listed in `partial_periods` when its end is after the as-of instant, after the
request's `time.end` (exclusive), or when its start is before the request's `time.start`.
The values are listed exactly as they appear in the rows, once each, in time order, so a
client matches them by equality. `partial_periods` is present, possibly empty, whenever
`time` is, so an empty list means "checked, none" rather than "unknown".

A timestamp without an offset is read as UTC, the same as a `time.start` or `time.end`
without one. A warehouse session in another zone that returns zoneless timestamps can shift
the boundary by that offset; a timestamp with an offset is compared exactly. A NULL time
value is not a period and is skipped. A value that is not an ISO date or timestamp fails the
call loudly: `DATE_TRUNC` cannot produce one, so it means the server is wrong.

Not done: a data-freshness check (the latest loaded row). A period that ended before the
as-of instant but whose data is still loading is reported complete. Freshness needs a
warehouse query per answer, or load metadata the model does not carry.

### The row limit is reported, not guessed

`row_limit` is the limit the executed statement carried: the request's `limit` or the
deployment's row cap, whichever is smaller, as the statement policy clamped it (the row cap
for a statement without a `LIMIT`, such as `SHOW`, and for `EXPLAIN`). `limit_reached` is
true when the rows returned equal `row_limit`.

Chosen over `truncated`: fetching `row_limit + 1` rows would tell whether more rows existed,
but it changes the SQL the receipt hashes and shows (`LIMIT 1001`), which `verify_receipt`
compares against a recompile. So the server states the fact it knows, that the limit was
reached, and the name says so: when `limit_reached` is true the result may continue past the
last row; when false it did not. A result that holds exactly `row_limit` rows reports true,
the conservative side.

### Labels and units come from the Vecten extension

Ossie 0.1.1 has no unit anywhere and no display name on metrics. A field has `label`, which
the schema describes as "Label for categorization", not as a display name, and metrics have
none, so it is not used. `description` and `ai_context` are prose for agents, not column
headers. The Vecten extension (the `COMMON` vendor entry that already carries additivity)
gains two optional keys on metrics and on fields:

- `label`: a display name, 1 to 100 characters, no line breaks.
- `unit`: what a value is measured in, such as `EUR`, `%` or `orders`, 1 to 32 characters, no
  line breaks. It is a display string only: no value is ever scaled or converted by it.

The validator rejects any other type or length as `invalid_extension`, as it does for the
existing keys. Field extensions were not validated before; they now are, for these two keys.

`column_info` has an entry per output column with `kind` (`metric`, `dimension` or
`time_dimension`), plus `label` and `unit` only when the model declares them. Nothing is
derived from a name: an absent label means the client shows the column name. The extension is
read through the same metadata visibility rule as `describe`, so a label on an element whose
extension mentions a denied column is withheld, as `describe` withholds it.

### Refusal messages are rendered on the server

Each compiler refusal gains `message`: one or two sentences saying what went wrong, with the
context values (metric and field names, datasets, candidates, suggestions, accepted rules)
written into the text, and a sentence starting "Next step:". `reason` and `context` are
unchanged, so code that branches on them keeps working. Every reason the compiler can return
has a template, and a test fails when a reason has none. Errors that are not compiler
refusals (malformed requests, `app_scope`, `invalid_parent_receipt`) are already returned as
plain text and do not change.

### `time` appears only with a grain

A request with only `start` and `end` filters without grouping, so there is no time column to
name; `time` and `partial_periods` are then absent. A partial range in that case is visible
in the request itself.

## Not done

- **Allowed grains per time dimension.** The model has no place to say which grains a time
  dimension supports: Ossie's `dimension` has only `is_time`, and the dataset `grain` key in
  the Vecten extension states the dataset's row grain for semi-additive rollups, not which
  query grains are allowed. The compiler accepts all five grains on every time dimension, so
  the card offering day to year matches the server. Restricting grains would be a new model
  rule and a new refusal; that is a separate change.
- **`truncated` from an extra row**, for the receipt reason above.
- **Units on `sql-exec` columns.** Its columns are whatever the agent's SQL names; no model
  element backs them.

## Risks

- **A wrong unit in the model** shows a wrong unit on the card. The unit is the model
  author's statement, reviewed like any other definition; the server never infers one.
- **Response size.** `column_info` adds one small object per output column and `time` a list
  no longer than the number of periods returned, which the row cap bounds; in practice it
  holds the last period and, with a `start`, the first.
