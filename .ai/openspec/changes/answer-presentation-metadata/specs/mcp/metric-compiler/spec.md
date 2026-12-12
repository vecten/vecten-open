## ADDED Requirements

### Requirement: Response names the time column and its partial periods

When a request sets `time.grain`, a compiled response SHALL carry `time` with `column` (the
output column holding the truncated time dimension), `grain`, `as_of` (the receipt's issue
time as an ISO 8601 UTC timestamp) and `partial_periods`. `partial_periods` SHALL list, once
each, in time order and exactly as they appear in the rows, the period values whose period
ends after `as_of`, ends after the request's `time.end`, or starts before the request's
`time.start`. A timestamp without an offset SHALL be read as UTC. A request without a grain
SHALL carry no `time`.

#### Scenario: Current month by month

- **WHEN** on 2026-12-12 a person asks for `total_revenue` by month of `order_date` for 2026
- **THEN** `time` is `{"column": "order_date", "grain": "month", ...}` and `time.partial_periods` lists the December value only

#### Scenario: Range starting mid-period

- **WHEN** the request sets grain `month` and `start` 2026-01-15
- **THEN** `time.partial_periods` lists the January value

#### Scenario: Closed past range

- **WHEN** the request covers 2025 by quarter and runs in 2026
- **THEN** `time.partial_periods` is empty

#### Scenario: Range without a grain

- **WHEN** the request sets only `start` and `end`
- **THEN** the response carries no `time`

### Requirement: Response describes each output column

A compiled response SHALL carry `column_info`, an object keyed by every output column name,
whose entry holds `kind` (`metric`, `dimension` or `time_dimension`), and `label` and `unit`
only when the model's Vecten extension on that metric or field declares them and the element's
metadata is visible to the caller. The server SHALL NOT derive a label or a unit from a name.

#### Scenario: Declared unit and label

- **WHEN** `net_revenue` declares label `Net revenue` and unit `EUR`, and is requested by `country`, which declares nothing
- **THEN** `column_info` is `{"country": {"kind": "dimension"}, "net_revenue": {"kind": "metric", "label": "Net revenue", "unit": "EUR"}}`

#### Scenario: Nothing declared

- **WHEN** no requested metric or field declares a label or unit
- **THEN** each `column_info` entry holds only `kind`

### Requirement: Refusal carries a plain-language message

Every refusal SHALL carry `message`: the reason in plain language with the values of its
context written into the text, followed by a next step starting "Next step:". `reason` and
`context` SHALL be unchanged. Every reason code the compiler returns SHALL have a message.

#### Scenario: Unknown metric with suggestions

- **WHEN** a request names `turnover` and the nearest metric is `total_revenue`
- **THEN** the refusal keeps reason `unknown_metric` and its context, and `message` names `turnover` and `total_revenue` and says to retry with a suggestion or search

#### Scenario: Join required

- **WHEN** a request is refused with `join_required` between `orders` and `customers`
- **THEN** `message` names both datasets and says to finish the skeleton and run it with `sql-exec`
