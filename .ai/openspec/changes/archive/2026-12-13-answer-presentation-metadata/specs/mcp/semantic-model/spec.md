## ADDED Requirements

### Requirement: Display label and unit through the Vecten extension

A metric's or a field's Vecten extension MAY carry `label`, a display name of 1 to 100
characters, and `unit`, what its values are measured in, of 1 to 32 characters; neither may
hold a line break. The validator SHALL report any other value as `invalid_extension` naming
the element and the key. A unit SHALL only be displayed, never used to scale or convert a
value.

#### Scenario: Metric with a currency

- **WHEN** `net_revenue` carries `{"vecten": {"label": "Net revenue", "unit": "EUR"}}`
- **THEN** the model validates and `query_metrics` reports that label and unit for the column

#### Scenario: Unit of the wrong type

- **WHEN** a field's extension carries `"unit": 100`
- **THEN** validation fails with `invalid_extension` naming the field and `unit`
