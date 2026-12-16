# Field labels and units from dbt

A field may carry a `label` and a `unit` in its Vecten extension, and `query_metrics` returns
them in `column_info`, so the answer card can say "Country" instead of `sales_order.country`.
In a dbt project nobody can set them: the generator writes `osi/datasets.json` and the file
must not be edited by hand, and the generator reads only `meta.osi.synonyms` from a column.

What changes:

- The generator reads `meta.osi.label` and `meta.osi.unit` from a mart column and writes them
  into the field's Vecten extension.
- A value the extension would reject fails the generation, naming the model, the column and
  the key, as a bad `synonyms` value does.

Nothing changes for a column that declares neither, and no existing key changes.
