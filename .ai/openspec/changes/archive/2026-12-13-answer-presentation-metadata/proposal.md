# Say how to present an answer, from the server

The answer card shows `query_metrics` results to finance readers, and the card may never
compute or invent a figure or a fact about one. A review of the card found five things it had
to guess, each of which a reader can misread:

- **Which column is time, at what grain.** The card guessed from the values.
- **Whether the rows were cut.** The card parsed `LIMIT n` out of `sql_template`.
- **Whether a period is complete.** On 12 December, "December" was plotted as a full month.
- **What a figure is in, and what a column is called.** Figures showed as `30426.00` with no
  currency, columns as raw names such as `order_date`.
- **What a refusal means.** Refusals carry codes (`join_required`, `rollup_not_allowed`) that
  a person cannot read.

Plain agents such as Claude Code read the same body and have the same gaps.

What changes:

- A compiled `query_metrics` answer carries `time` (the output column, its grain, the as-of
  instant and the periods that are incomplete) when the request has a time grain, and
  `column_info` (per output column: its kind, and the label and unit the model declares).
- `query_metrics` and `sql-exec` answers carry `row_limit` and `limit_reached`.
- A refusal carries `message`: the reason in plain language with its context, and a next step.
- The Vecten extension on metrics and fields accepts `label` and `unit`, validated with the
  model.

Every addition is a new optional key. No existing key changes, the text content and the
structured content stay one document, and the SQL a receipt hashes is unchanged.

Not in this change: the card reading the new keys (its owners wire it after this merges), and
allowed grains per time dimension, which the model cannot express today (see design.md).
