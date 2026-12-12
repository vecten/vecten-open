# Tasks

Each task starts with a failing test.

## 1. Model

- [x] 1.1 Validator: `label` and `unit` in the Vecten extension on metrics and fields, with type and length checks

## 2. Compiler

- [x] 2.1 `time` with `column` and `grain` on a compiled answer whose request sets a grain
- [x] 2.2 `column_info` per output column: `kind`, and `label` and `unit` when declared and visible
- [x] 2.3 `message` on every refusal, with a template for every reason; refusal goldens updated

## 3. Server

- [ ] 3.1 Executor: `row_limit` from the executed statement and `limit_reached`
- [ ] 3.2 Partial periods: a pure function of rows, grain, range and as-of instant
- [ ] 3.3 `query_metrics`: `time.as_of` from the receipt and `time.partial_periods`, identical in text and structured content

## 4. Docs and consumers

- [ ] 4.1 Docs: response fields and refusal messages in `docs/query-metrics.md`, the extension keys in `docs/semantic-model.md`, the sql-exec fields, the changelog
- [ ] 4.2 The answer card reads `time`, `column_info`, `row_limit`, `limit_reached` and `message` instead of inferring them (owned by the answer card's change)
