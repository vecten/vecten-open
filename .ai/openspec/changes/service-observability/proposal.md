## Status

Proposed for review; no implementation starts before the maintainers agree the design and the open decisions it lists.

## Why

When an agent or an operator debugs a deployed environment today, the evidence is unstructured. No package configures logging: the MCP server logs through uvicorn's text defaults, platform code through Airflow's task logger, and only the MCP audit log carries a correlation id (`request_chain_id`). Nothing exports traces or service metrics, and unhandled errors reach no tracker. An agent cannot follow one request from the MCP tool call to the warehouse query, or tell a slow query from a slow tool. [MCP audit](../../../../docs/mcp-audit.md) · [Operations](../../../../docs/operations.md)

## What Changes

Add one observability capability shared by the long-running processes (the MCP server and the host agent; Airflow keeps its own logging, with structured fields added to platform task logs):

- JSON log lines with level, logger, message, timestamp and a correlation id, the MCP `request_chain_id` where one exists.
- OpenTelemetry tracing and metrics, exported over OTLP only when an endpoint is configured; off by default, so self-hosted installs send nothing anywhere.
- Error reporting through the same OpenTelemetry pipeline, or an error tracker the operator configures, with secrets and personal data scrubbed.

## Impact

New requirements in [shared/observability](specs/shared/observability/spec.md). The [design](design.md) lists the processes, the configuration surface and the decisions left to the maintainers. The [tasks](tasks.md) group the work by PR. No change to the audit log's schema or retention.
