# Answer panels (MCP Apps)

An answer panel shows a `query_metrics` or `sql-exec` answer as a small page inside the chat:
a chart, the table, the definitions, the SQL behind a disclosure and the receipt. The person
can regroup or regrain the answer from the panel, which asks the server again and gets a new
receipt, and can report a wrong answer from it. Vecten ships one panel, the answer card.

Panels use [MCP Apps](https://github.com/modelcontextprotocol/ext-apps), the
`io.modelcontextprotocol/ui` extension of the Model Context Protocol. They are off by default.

## Turning panels on

Panels follow the `mcp_apps` setting. An admin switches it on in the admin panel's settings,
or through the settings API with `POST /api/admin/settings/set` and
`{"key":"mcp_apps","value":true}`. The change takes effect on the next request; nothing
restarts.

With the setting off, the server answers exactly as it did before panels existed: no tool
links to a panel, no panel is listed and reading one fails as an unknown resource.

## Which clients show them

A client shows panels only if it renders MCP Apps and says so, either on every request (the
current protocol) or once at `initialize` (the older handshake, which the server remembers
for that signed-in session).

| Client | Panels |
|---|---|
| Claude Desktop, Chat tab | Yes. Desktop declares the extension at `initialize`. |
| Claude Desktop, Code tab | Not reliably. It declares the extension and lists the panel, but it showed the panel in some sessions and not in others; use the Chat tab for panels. |
| claude.ai custom connectors | Expected, for a server reachable from the internet; not yet checked. |
| Claude Code (CLI, IDE extensions) | No. It gets the text answer, unchanged. |
| The MCP Apps reference host (`basic-host`) | Yes, once its client declares the extension. |

The deployment's plugin (`vecten mcp plugin`, see [the MCP](mcp.md#connecting-a-client))
connects these clients in one step and tells their agent to leave the chart and table to the
card.

A client that does not render MCP Apps loses nothing: its text answer is byte for byte the one
it gets with `mcp_apps` off.

## What the server adds while the setting is on

- **A link to the panel.** `query_metrics` and `sql-exec` carry
  `_meta.ui.resourceUri: "ui://vecten/answer-card"` for everyone who may call them. A client
  that does not render apps ignores it.
- **The panel itself.** `ui://vecten/answer-card` is listed and readable, as
  `text/html;profile=mcp-app`, by everyone who may call a tool that points at it.
- **A structured answer.** For a client that declared the extension, the tool result also
  carries the answer as `structuredContent`, the same document as the text.
- **`answer_card_query`.** The tool a panel calls to change an answer, listed as app-only
  (`_meta.ui.visibility: ["app"]`) and only to a client that declared the extension. It is
  refused for anyone else, and for any answer that is not the caller's own; see
  [Re-query from an answer panel](mcp-tools.md#re-query-from-an-answer-panel).

## What the answer card shows

- **Only figures the server returned.** The card never totals, rounds or derives a number.
  It groups the digits of a figure for reading ("64 236.50", with a narrow no-break space)
  and keeps the exact served value as the cell's tooltip. A copied figure leaves without the
  separator, so a spreadsheet reads it as a number.
- **A chart it can draw truthfully.** It stacks a metric only where the answer's additivity
  says the metric may be summed across those dimensions. It does not chart a result cut at
  the row limit or one with more than six series, leaves out values that are not numbers,
  breaks a line where a period is missing, and says when a line's scale does not start at 0.
  A stack puts the series with the largest served total at the bottom; a series keeps its
  colour wherever it sits.
- **The answer as the server describes it.** Column headings, the chart's tooltips and the
  grouping controls take the label and unit a model declares (`Net revenue (EUR)`); see the `label` and `unit` keys of
  [the Vecten extension](semantic-model.md#the-vecten-extension). With a time grain, the
  card names the periods the answer does not cover whole, such as the running month, and
  marks their rows. Without one, it may read month-start dates as months, and it says it
  cannot tell whether the last period is complete.
- **Where the answer came from.** The receipt, the model commit, the definitions with a "Not
  verified" mark where a metric is unverified, and the SQL.

## Changing an answer

The panel's controls remove a grouping or change the grain. Each change calls
`answer_card_query` with the receipt of the answer on show as `parent_receipt`. The new answer
has its own receipt and belongs to the same request chain in the
[audit](mcp-audit.md). After a change, the panel tells the chat's model which answer it now
shows, so the model cites the new receipt.

A change the server refuses or that fails keeps the answer on show, says why next to the
controls, and tells the model nothing. "Back to original answer" returns to the first answer
without asking the server again.

## Reporting a wrong answer

"Report a wrong answer" sends `report_feedback` with `raised_by: "user"`, one of the five
feedback categories, what the person expected, the question, the answer shown and the calls
behind it, at most 20. It becomes part of the [feedback loop](feedback-loop.md).

## Trying it on a laptop

Claude Desktop and claude.ai connect to custom connectors from Anthropic's cloud, so they
cannot reach the laptop stack's `https://mcp.localhost:8443/mcp`. To try panels locally, run
a local bridge such as `mcp-remote` from Claude Desktop's MCP configuration, with
`NODE_EXTRA_CA_CERTS` pointing at the stack's certificate in `.vecten/local-mcp.crt`.

Two things to know when trying it:

- **Desktop keeps a panel for the life of its connection.** After the server's panel changes,
  quit and reopen Desktop to see the new one.
- **A model change waits for a build.** An edit under `osi/`, such as a new `label`, is
  served only after a dbt build covers it; until then `model_health` reports "shipped,
  waiting for build".

## Security

A panel runs in a sandboxed frame inside the chat client and loads nothing from any origin;
[Security](../SECURITY.md#answer-panels) says why that is acceptable when the admin panel loads
no scripts at all.
