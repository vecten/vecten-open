## MODIFIED Requirements

### Requirement: Generator emits datasets from a dbt project
`vecten mcp import --dbt <path>` and the `platform` component's `dbt-build-local` SHALL run the same generator over a dbt manifest and catalog and write `osi/datasets.json`, one dataset per mart model, with database and schema names from `vecten.toml`, never from the local build target. It MUST NOT emit metrics.

#### Scenario: Dataset fields
- **WHEN** the generator writes a dataset
- **THEN** its `source` is `database.schema.alias`, its fields carry descriptions from `schema.yml`, `is_time` on columns named with `_at` or `_date`, dimension or fact from the catalog type, synonyms from `meta.osi.synonyms`, and a Vecten extension holding `label` and `unit` from `meta.osi.label` and `meta.osi.unit`

#### Scenario: Conventional dbt project
- **WHEN** the generator runs over a project with two mart models whose columns carry descriptions and one `order_date` column
- **THEN** `osi/datasets.json` holds two datasets with described fields and `order_date` marked `is_time`
- **AND** the output passes `vecten mcp validate` unchanged

#### Scenario: Local build names differ
- **WHEN** `dbt-build-local` built against a disposable Postgres named `local_dw`
- **THEN** `osi/datasets.json` names the production database from `vecten.toml`, not `local_dw`

#### Scenario: Metrics untouched
- **WHEN** the generator runs in a project whose `osi/metrics.json` holds three metrics
- **THEN** `osi/metrics.json` is unchanged and `osi/datasets.json` contains no metric

#### Scenario: Column label and unit
- **WHEN** a mart column `amount` declares `meta: {osi: {label: Order value, unit: EUR}}`
- **THEN** the field `amount` carries the Vecten extension `{"label": "Order value", "unit": "EUR"}`

#### Scenario: Label that is not one line of text
- **WHEN** a mart column `country` declares `meta.osi.label` as a list
- **THEN** generation fails naming the model, the column and `label`
