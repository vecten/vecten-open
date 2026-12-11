# Show answers as an interactive card in the conversation

Claude Code is Vecten's main interface; people also reach the same server from Claude chat
(claude.ai, Claude Desktop) and Cowork. Whichever client they use, they get rows back, but the
receipt, the definitions used and the way to report a wrong answer reach them only if the
agent mentions them. MCP Apps, an extension of the Model Context Protocol, let a tool name a
`ui://` resource that the client renders in a sandboxed frame beside the tool's result. The
frame talks to the server only through the client, so every call it makes is a tool call
under the person's own sign-in.

This change adds one app, the **answer card**, to `query_metrics` and `sql-exec`. It shows the
rows as a table or chart, the receipt, the definitions and the SQL, lets the person change the
grouping or the time grain, and sends a wrong-answer report in one step. It is off by default
behind the `mcp_apps` setting.

What changes:

- `query_metrics` and `sql-exec` return their response body as structured content as well as
  text, and name the answer card when the setting is on.
- The server lists the answer card as a resource and adds `answer_card_query`, a tool only
  the card calls, which runs a `query_metrics` request linked to the answer it changes.
- The audit links each card query to the answer it came from.
- A new setting, `mcp_apps`, switches the card on.

## Hosts

| Host | Renders MCP Apps | What the person gets in this change |
| --- | --- | --- |
| Claude chat (claude.ai, Claude Desktop) | Yes, documented | The answer card |
| Claude Code (CLI, VS Code, JetBrains, desktop, web) | Not documented | Today's text answer; how panels reach Claude Code is decided by the spike in task 0.1 |
| Cowork | Not confirmed | Today's text answer until confirmed |
| Any other client without the extension | No | Today's text answer |

Claude Code is the host that matters most and the one that does not render apps today. The
server side of this change is host-agnostic: the structured content, the `ui://` resource and
`answer_card_query` are what any route to Claude Code needs. The route itself is the first
open question in the design.

Not in this change: the receipt viewer, the metric explorer, admin views and apps that
extensions declare. Each is a later change on the same resource registry.
