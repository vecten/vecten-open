# Observable services

**Proposed.** Make every long-running Vecten process emit evidence an agent can follow, without sending anything off the operator's infrastructure unless the operator configures a destination.

## Processes in scope

| Process | Logging today | Proposed |
| --- | --- | --- |
| MCP server (`vecten-mcp`) | uvicorn text defaults; audit rows in Postgres carry `request_chain_id` | JSON logs with `request_chain_id`; spans per tool call and warehouse query; request rate, error and latency metrics per tool |
| Host agent (`deploy/vm/apply.py`, Python 3.9, standard library only) | plain text | JSON lines with the ship id, standard library only; no OpenTelemetry dependency, since the agent must stay dependency-free |
| Platform task code in Airflow | Airflow task logger | structured fields (connector, run id) added to Airflow's records; Airflow's own OpenTelemetry integration for traces and metrics |
| CLI (`vecten`) | human-readable output | unchanged for humans; `--json` output already serves agents |

## Configuration

Standard OpenTelemetry environment variables (`OTEL_EXPORTER_OTLP_ENDPOINT`, `OTEL_SERVICE_NAME`, `OTEL_RESOURCE_ATTRIBUTES`), surfaced as settings in `vecten.toml` and passed by the stack generator. No endpoint, no export. Logs are JSON whenever the process runs in a container, text on a terminal.

## Decisions for the maintainers

1. Whether the open-source edition ships the OpenTelemetry SDK as a dependency of `vecten-mcp`, or only behind an extra.
2. Which fields are never logged (question text, SQL, identities): the audit log already caps and redacts evidence; logs should not reintroduce it.
3. Whether error reporting is OpenTelemetry-only, or also supports an error tracker's SDK.
4. A local collector (OpenTelemetry Collector or Jaeger) in the developer stack, for the Docker test tier.
