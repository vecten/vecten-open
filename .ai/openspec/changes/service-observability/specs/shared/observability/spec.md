## ADDED Requirements

### Requirement: Structured logs with a correlation id

The MCP server and the host agent SHALL write one JSON object per log line with timestamp, level, logger and message. A line written while handling an MCP request SHALL carry that request's `request_chain_id`, and a line written by the host agent SHALL carry the ship id.

#### Scenario: Tool call log line

- **WHEN** the MCP server handles a tool call
- **THEN** every log line it writes for that call parses as JSON and carries the call's `request_chain_id`

### Requirement: Traces and metrics only to a configured endpoint

The MCP server SHALL emit OpenTelemetry spans for each tool call and warehouse query and metrics for request count, errors and latency per tool, exported over OTLP only when the operator configures an endpoint.

#### Scenario: No endpoint configured

- **WHEN** no OpenTelemetry endpoint is configured
- **THEN** the server opens no connection for telemetry and serves requests as before

#### Scenario: Endpoint configured

- **WHEN** an OTLP endpoint is configured and a tool call runs a warehouse query
- **THEN** the collector receives a tool-call span with a child query span and the per-tool metrics

### Requirement: Errors reported without secrets

An unhandled error in the MCP server SHALL be reported to the configured error destination with the release and environment, and without secret values, credentials or question text.

#### Scenario: Error while holding a credential

- **WHEN** a request fails while a warehouse credential is in scope
- **THEN** the error report names the release, environment and exception type and contains no credential
