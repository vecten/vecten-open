# Design

## Context

MCP Apps (the `io.modelcontextprotocol/ui` extension) work like this: a tool's `_meta.ui.resourceUri`
names a `ui://` resource of type `text/html;profile=mcp-app`. The client reads it, renders it
in a sandboxed iframe, and sends it the tool's input and result. The frame calls tools and
sends messages through the client over `postMessage`. The client holds the person's token, so
the frame never sees a credential and cannot reach the server or any other origin directly.

Vecten's existing analytics apps (Streamlit) read as an app principal: every viewer sees the same data.
An MCP App reads as the viewer. It is not a replacement for analytics apps: it lives in one
conversation and holds no state.

## Decisions

### The card never computes a number

Every figure on the card comes from a server response with its own receipt. The card shows
no client-side totals, subtotals or averages. Changing the grouping or the grain is a new
`answer_card_query` call, not a regrouping of rows already loaded. Charts follow the
response's `rows_may`: a stacked or summed view appears only for `additive` metrics, and for
`semi_additive` ones never across their guarded time dimension. This is the rule that keeps
a chart from showing a number the compiler would refuse to produce.

### The model sees the same rows as today

The text content the model reads is unchanged, and the structured content carries the same
body. Giving the card more than the model would let the person and the agent reason about
different data. Trimming the model's copy to save tokens is a later decision, made on
measurements.

### One app-only tool, linked to its parent answer

The card could call `query_metrics` itself, but then the audit could not tell a card query
from an agent query, nor link it to the answer it changes. `answer_card_query` takes the
`query_metrics` request plus `parent_receipt`. The server refuses it unless the parent is a
receipt of the same principal, compiles it through the same path as `query_metrics`, and
writes its audit row under the parent's request chain. Its visibility is `["app"]`.

A client that does not support the extension would show an app-only tool to the model. The
server therefore lists `answer_card_query` only in sessions whose client declared the
extension, and only while `mcp_apps` is on. The server decides per request, from the
capabilities that request declares (see "Capabilities in stateless mode").

### Wrong-answer reports use the existing tool

The card calls `report_feedback` with `raised_by: "user"`, the question, and as `tool_calls`
the original call and any card queries that followed it. The person picks the category and
writes the expected answer. No new feedback path is added, so rate limits, caps, redaction
and gap folding apply unchanged.

### The bundle is one static file with no build step

For v1 the card is one hand-written HTML file under `vecten_mcp/assets/apps/`, with inline
script and style and charts drawn as inline SVG. It loads nothing from any other origin, and
its resource declares a CSP with no connect, script, style or frame domains. This keeps the
repository Python-only. A TypeScript build (Vite, single-file output) is worth its toolchain
cost only once there are three or more apps; that is a separate decision, as it adds a
dependency.

### Chart design rules

The charts follow these rules. Each names its source; where the card departs from a source, the
rule says why.

- **Axis ticks are marks the card chooses, not data.** Value-axis ticks are round numbers
  (1, 2 or 5 times a power of ten, about five of them, 0 whenever it is in range), drawn in an
  axis group hidden from assistive technology. They are the one number the card writes itself;
  every data value printed (bar labels, tooltips, the table) is a served value, digits grouped.
  ([d3 ticks](https://github.com/d3/d3-array/blob/main/src/ticks.js), [Heckbert, "Nice Numbers"](https://www.ri.cmu.edu/publications/nice-numbers-for-graph-labels))
- **Bars and stacks start at 0; lines start at 0 when that stays readable.** A line includes 0
  when its values reach or cross 0, or spread over more than a sixth of their largest size
  (Excel's auto-axis rule); otherwise the axis zooms to round bounds with a step of room below
  the lowest value, and the note "Scale does not start at 0" stays. A 2% move around 50 000 gets
  49k to 51k. IBCS CH 1.1 allows zooming only for indexed data; the card follows Few,
  Datawrapper and ONS, which allow a cut line axis, because a line flattened against 0 hides
  the movement finance readers ask about.
  ([Datawrapper](https://www.datawrapper.de/academy/why-our-column-and-bar-charts-start-at-zero), [Few](https://perceptualedge.com/example14.php), [ONS](https://service-manual.ons.gov.uk/data-visualisation/guidance/axes-and-gridlines), [MS KB q101939](https://techshelps.github.io/MSDN/KB/Source/excel/q101939.htm))
- **Gridlines are faint, one per tick; the zero line is stronger.** 1px solid, one faint step
  off the panel (`--chart-grid`); the zero line and the crosshair stand at 3:1 or more. No
  minor gridlines. ([Few, grid lines](https://www.perceptualedge.com/articles/dmreview/grid_lines.pdf), [ONS](https://service-manual.ons.gov.uk/data-visualisation/guidance/axes-and-gridlines))
- **Ticks read 0 · 10k · 20k.** Once an axis reaches ten of a unit, ticks use a lowercase
  k, m or bn (bn, not b, as finance writing spells billion); below that they are whole
  numbers grouped like the table (8 000). The decimal mark is the point the served values use,
  and the unit stays in the chart heading. Tick labels are right-aligned in a gutter with
  tabular figures, not left-aligned inside the plot as the guidelines suggest: a gutter keeps
  them off the lines and lines up their magnitudes.
  ([IBCS UN 1.2, SI 5.2](https://www.ibcs.com/wp-content/uploads/2026/06/IBCS_v1-2_2024-05-16.pdf))
- **Series are named at their line ends; a key is the fallback.** Two to four series with
  names that fit uncut, on a card at least 560 px wide, are named at their line ends; names
  that would collide are moved apart and tied to their line by a leader line. Five or six
  series, a narrower card or a long name get a key above the plot, ordered as the line ends
  sit (top first) or, for a stack, as the segments sit (top first). Key swatches mirror the
  mark (a line or a block) and key text is set in text ink, so colour is never the only key.
  ([IBCS UN 2.3, EX 2.4](https://www.ibcs.com/wp-content/uploads/2026/06/IBCS_v1-2_2024-05-16.pdf), [Datawrapper keys](https://www.datawrapper.de/blog/color-keys-for-data-visualizations))
- **One tooltip lists every series at a period.** Pointer, tap or drag snaps a crosshair (a
  band for bars and stacks) to the nearest period and lists each series' served value with its
  name: lines highest first, as they sit; stacks top down; a bar its own value. The chart is
  one tab stop: Left and Right step, Home and End jump, Escape hides; the tooltip is a polite
  status region, built from text nodes, and kept inside the frame. Every value is also in the
  table. ([WCAG 1.4.13](https://www.w3.org/WAI/WCAG22/Understanding/content-on-hover-or-focus.html), [IBCS CO 5.3](https://www.ibcs.com/wp-content/uploads/2026/06/IBCS_v1-2_2024-05-16.pdf))
- **Partial periods look partial.** A period in `time.partial_periods` gets a dashed line into
  it with a hollow point, outlined bars and segments with a light fill, an asterisk on its axis
  label explained under the chart, and "partial" in the tooltip.
  ([IBCS UN 3.2](https://www.ibcs.com/wp-content/uploads/2026/06/IBCS_v1-2_2024-05-16.pdf), [SWD](https://www.storytellingwithdata.com/blog/how-to-represent-partial-data))
- **No stack totals.** The card does not compute a total; the axis gives the scale and the
  table the exact figures. ([Few, grid lines](https://www.perceptualedge.com/articles/dmreview/grid_lines.pdf))

### Rendering treats content as untrusted

Questions, cell values, field descriptions and `ai_context` are rendered as text nodes only.
The card does not use `innerHTML`, does not evaluate content, and builds no links from data.

### Claude Code is the target host, and its route is open

Claude Code does not document rendering MCP Apps in the CLI, the VS Code and JetBrains
extensions, the desktop app or the web. It documents images in tool results and, in the VS
Code extension, plugin mods that draw panels. The routes, in the order they should be tried:

1. **A link to the same panel on the MCP host.** When the client did not declare
   `io.modelcontextprotocol/ui`, the text content ends with one line linking to
   `https://mcp.<domain>/apps/answer/<receipt id>`. The page serves the same bundle behind the
   existing sign-in gate, opens only for the receipt's owner or an admin (the
   `verify_receipt` rule), and makes its calls to the tool service as the signed-in person.
   It works in every client, including a terminal. The audit stores no rows, so opening the
   page reruns the request: the page states the time it ran, its new receipt and the original
   receipt, and the audit links both in one request chain. Numbers can differ from the chat
   answer if the warehouse changed in between; the page says so when the SQL hashes match but
   the row counts differ.
2. **A mod in the Vecten Claude Code plugin** that renders `ui://` resources in the VS Code
   extension's panel. Vecten already ships a Claude Code plugin. Whether a mod can host a
   sandboxed frame and relay tool calls through the session is unknown; the spike answers it.
3. **Claude Code adds MCP Apps support.** Nothing in the server would change.
4. **An inline chart image** in the tool result. Static, adds image tokens to the model's
   context on every answer, and carries no receipt link. Last resort.

Task 0.1 spikes routes 1 and 2 and records the result here before task 1 starts. Route 1
changes the text content for clients without the extension, which the next decision
otherwise forbids; that exception is part of what the spike decides.

## Risks

- **A wrong chart.** Mitigated by the additivity rule above and by tests that assert which
  views are offered for each additivity class.
- **Divergence between person and agent.** The card pushes a one-line summary of each
  re-query to the model with `ui/update-model-context`, naming the new receipt.
- **Data leaving the audited path.** There is no download or copy-all control in v1.
  Clients may still allow selecting text in the frame; that is the same exposure as the
  text answer.
- **The main host does not render apps.** Until the Claude Code route lands, most people
  see no change. The spike comes first so this change does not ship value only to Claude
  chat users.
- **Spec maturity.** The extension's spec and SDK are pinned to one version.
- **SDK support.** Checked (task 1.1): `mcp` 2.3.0 takes `meta` on `add_tool` and on resources,
  a `mime_type` on resources, `structured_content` on results and `extensions` in the client's
  capabilities. No SDK change is needed.
- **Capabilities in stateless mode.** The server runs streamable HTTP with `stateless_http=True`,
  so the SDK keeps nothing from `initialize`. On protocol `2026-07-28` and later every request
  declares the client's capabilities in its envelope. A client on the older handshake declares
  them once, at `initialize`, and sends none afterwards: the MCP Apps reference host
  (`basic-host`) does this, and saw the card but could not change it. The server therefore
  records, at an authenticated `initialize`, whether it declared the extension, keyed by
  principal, OAuth client and session and kept for the longest session lifetime; a request is
  from an app client when it declares the extension itself or its session recorded it. The
  record is written through the SDK's server middleware, which the SDK marks provisional; a test
  covers the handshake path so an SDK change fails it.

- **A parent not yet in the audit.** Audit rows are written from a queue, so for a few
  milliseconds after an answer returns, its row may not be stored. A card query in that window
  is refused with `invalid_parent_receipt` and can be retried; it never runs unchecked. People
  act on a card seconds after it renders, so the window does not arise in use.

## Open questions

- The Claude Code route (see above), decided by task 0.1.

- The default for `mcp_apps` once the card is proven: stay off, or turn on in the next minor.
