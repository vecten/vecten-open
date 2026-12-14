# Tasks

Each task starts with a failing test.

## 1. Server

- [x] 1.1 Server instructions at `initialize`, the same for every client, with the answer card guidance conditional on the client showing it
- [x] 1.2 `query_metrics` description names the questions it answers
- [x] 1.3 `search`, `describe` and `query_metrics` ask clients to load them up front (`anthropic/alwaysLoad`)

## 2. Plugin per deployment

- [x] 2.1 Check that a Claude Code plugin's `.mcp.json` connects an HTTP MCP server with OAuth, and whether Claude Desktop installs the same plugin; record the result in design.md
- [x] 2.2 `ask` skill whose body is the server instructions' text, from one source in `vecten_shared.agent_guidance`
- [x] 2.3 `vecten mcp plugin --env <env>` writes the deployment's plugin and marketplace into the project
- [ ] 2.4 Against a deployed MCP: install the plugin in claude.ai and Claude Desktop's Chat tab from the project repository's git URL, sign in, and record in design.md whether the `ask` skill and the answer card both work

## 3. Docs

- [x] 3.1 docs/mcp.md leads with installing the plugin, docs/cli.md lists `vecten mcp plugin`, docs/mcp-tools.md describes the server instructions, and docs/mcp-apps.md points to the plugin
