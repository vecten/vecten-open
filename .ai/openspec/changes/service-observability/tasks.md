# Implementation

Each PR targets the open release branch and records which scenarios it satisfies.

- [ ] **PR 1: decisions.** Settle the four decisions in the design on the issue and amend this change.
- [ ] **PR 2: JSON logs.** A logging setup in `vecten-shared` used by the MCP server; the host agent's standard-library formatter (byte-identical Scaleway copy); a test asserting each line parses as JSON with the correlation id.
- [ ] **PR 3: tracing and metrics.** OpenTelemetry for the MCP server with spans per tool call and warehouse query and per-tool metrics; exporter configured only by `vecten.toml`; Docker-tier test against a local collector.
- [ ] **PR 4: errors and docs.** Error reporting with scrubbing; docs/operations.md and the scaffold runbook describe the settings and what each process emits.
