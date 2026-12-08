## Why

Deployed PostgreSQL clients can accept an unexpected server certificate. The private network and an encrypted connection alone do not authenticate the endpoint.

## What Changes

Verify the server during database setup, application connections, backup and administrator access. Ship trust material with the release so existing deployments acquire it on their next ship.

## Impact

Affects the cloud providers, CLI, platform and MCP. A missing or untrusted CA stops the affected connection.
