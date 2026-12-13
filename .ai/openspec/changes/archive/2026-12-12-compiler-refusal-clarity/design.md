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
The `difflib` cutoff rises from 0.4 to difflib's default, 0.6. With fields gone, the test
for a name only a field is close to (`markets`, a synonym of `country`) still got `cents`
at 0.5, a metric sharing three letters. Real typos and synonyms in the tests score above 0.89
(`total_revenu`, `turnovr`, `gross sale`), so 0.6 keeps them and drops such leads. An empty
list is returned when nothing is that close.

## Not done

- A new refusal reason for the unselected sort (see above).
- Suggestions on `unknown_field`.
