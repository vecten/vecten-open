# Tasks

Each task starts with a failing test.

## 1. Server

- [x] 1.1 Server instructions at `initialize`, the same for every client, with the answer card guidance conditional on the client showing it
- [x] 1.2 `query_metrics` description names the questions it answers
- [x] 1.3 `search`, `describe` and `query_metrics` ask clients to load them up front (`anthropic/alwaysLoad`)

## 2. Plugin per deployment

- [ ] 2.1 Check that a Claude Code plugin's `.mcp.json` connects an HTTP MCP server with OAuth, and whether Claude Desktop installs the same plugin; record the result in design.md
- [ ] 2.2 `ask` skill rendered from the know-how sources, carrying the server instructions' guidance
- [ ] 2.3 `vecten mcp plugin --env <env>` writes the deployment's plugin and marketplace into the project

## 3. Docs

- [ ] 3.1 docs/mcp.md and docs/mcp-apps.md lead with installing the plugin; the server instructions are listed in docs/mcp-tools.md
