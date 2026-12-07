# Show answers as an interactive card in the conversation

A person who asks a question through Claude or another chat client gets rows back, but the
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

Clients without MCP Apps support see what they see today.

Not in this change: the receipt viewer, the metric explorer, admin views and apps that
extensions declare. Each is a later change on the same resource registry.
