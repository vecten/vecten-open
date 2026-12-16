# Tell the agent that Vecten answers the organisation's metric questions

A person who connects Vecten to Claude often has other sources connected too: a general data
connector, files, chart tools. Nothing the server sends tells the agent that Vecten holds the
organisation's governed definitions, so the agent may answer a metric question from another
source, redraw the answer card's chart with another tool or reprint the whole table under the
card. Connecting is also a manual step per client, with the deployment's URL typed in by hand.

What changes:

- The server returns `instructions` at `initialize`, the place every MCP client reads guidance
  for the whole session: answer the organisation's metric questions with Vecten's tools, keep
  the receipt, and leave the chart and table to the answer card when the client shows it.
- `query_metrics` describes itself by the questions it answers, so an agent that loads tools
  on demand finds it.
- `vecten mcp plugin` writes a plugin for one deployment into the project: the MCP connection
  with that deployment's URL and an `ask` skill with the same guidance, so installing the
  plugin is the whole setup.

Instructions guide the agent; they cannot switch off another connector or outrank another
source's instructions. They are written to be specific about their scope, the organisation's
metrics, so they win where they apply.
