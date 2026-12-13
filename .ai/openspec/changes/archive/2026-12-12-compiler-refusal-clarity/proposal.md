# Make two compiler refusals point at the real fix

Two refusals send an agent, or a person reading the answer card, the wrong way:

- **Sorting by a field the query does not select** (#295) is refused as `unknown_field` with
  only `{"field": ...}`, which reads as a typo. The field exists; the fix is to select it or
  drop the sort.
- **`unknown_metric` suggests fields** (#296). Its suggestions mix field names and field
  synonyms into the metric names, so an agent that follows one (`country` for `gross_margin`)
  is refused again.

What changes:

- An `order_by` item naming a real field or metric of the model that is not in the output
  keeps reason `unknown_field` and gains `selected: false` and `output`, the query's output
  column names. A name the model does not know keeps today's context.
- `unknown_metric` suggests metric names, matched on metric names and metric synonyms only.
  A match must be at least 0.6 similar (difflib's default, up from 0.4); an empty list is
  returned rather than a field or a weak lead.

Both stay within today's reason codes, so a client branching on `reason` is unaffected.
