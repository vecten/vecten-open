## MODIFIED Requirements

### Requirement: Structured refusal
When a request cannot be compiled the tool SHALL return a refusal with a reason code from `join_required`, `unknown_metric`, `unknown_field`, `ambiguous_dataset`, `dialect_missing`, `rollup_not_allowed`, a context object, and a SQL skeleton built from the dataset sources and the relationship join condition. An `unknown_metric` refusal SHALL suggest only metric names, matched on metric names and metric synonyms the caller may see. An `unknown_field` refusal for an `order_by` item that names a field or metric the caller may see but the request does not output SHALL carry `selected: false` and `output`, the request's output column names.

#### Scenario: Join required
- **WHEN** the metric lives on `orders` and a dimension lives on `customers`
- **THEN** the refusal has reason `join_required`, context naming both datasets and the relationship with its columns, and a skeleton joining the two sources on those columns

#### Scenario: Unknown metric
- **WHEN** the request names a metric that does not exist
- **THEN** the refusal has reason `unknown_metric` and context listing the nearest metric names, matched on metric names and metric synonyms

#### Scenario: Only a field is close
- **WHEN** the request names metric `markets` and the only close name is the synonym of field `country`
- **THEN** the refusal has reason `unknown_metric` and no suggestion

#### Scenario: Sort on a field the request does not select
- **WHEN** the request selects `total_revenue` and sorts by `country`, a dimension it does not request
- **THEN** the refusal has reason `unknown_field` and context `{"field": "country", "selected": false, "output": ["total_revenue"]}`

#### Scenario: Sort on a name the model does not know
- **WHEN** the request sorts by `colour`, which is no field or metric
- **THEN** the refusal has reason `unknown_field` and context `{"field": "colour"}`
