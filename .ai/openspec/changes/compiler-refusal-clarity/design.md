# Design

## Decisions

### Keep `unknown_field` for a sort on an unselected field

#295 offers a new reason (`order_by_not_selected`) or extra context on `unknown_field`. The
extra context is chosen: it is backward compatible for every client that branches on
`reason`, and the refusal table keeps six codes. The context is
`{"field": <as written>, "selected": false, "output": [<output column names>]}`, the output
in select order (dimensions, the time column, metrics). "Real" means a field of any dataset
or a metric, matched on the name as written (`dataset.field` or a bare name) and hidden when
the caller may not see it, so the refusal never confirms a denied field exists. A name that
matches nothing keeps `{"field": ...}`.

### `unknown_metric` suggests metrics only

`SemanticModel.suggestions` takes the kinds to offer, defaulting to metrics; the compiler asks
for metrics. Field names and field synonyms are no longer offered for an unknown metric. A
field-suggestion path for `unknown_field` would pass the field kind; it is not built here.
The `difflib` cutoff stays at 0.4: with fields gone, the remaining matches are metrics, and
no test shows a weak metric match that a tighter cutoff would drop without also dropping
real typos.

## Not done

- A new refusal reason for the unselected sort (see above).
- Suggestions on `unknown_field`.
