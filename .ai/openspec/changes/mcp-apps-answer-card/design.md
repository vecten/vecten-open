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
extension at initialize, and only while `mcp_apps` is on.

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

### Rendering treats content as untrusted

Questions, cell values, field descriptions and `ai_context` are rendered as text nodes only.
The card does not use `innerHTML`, does not evaluate content, and builds no links from data.

## Risks

- **A wrong chart.** Mitigated by the additivity rule above and by tests that assert which
  views are offered for each additivity class.
- **Divergence between person and agent.** The card pushes a one-line summary of each
  re-query to the model with `ui/update-model-context`, naming the new receipt.
- **Data leaving the audited path.** There is no download or copy-all control in v1.
  Clients may still allow selecting text in the frame; that is the same exposure as the
  text answer.
- **Spec maturity.** The extension's spec and SDK are pinned to one version. Hosts
  differ: claude.ai, Claude Desktop, ChatGPT and VS Code render apps; terminal clients such
  as Claude Code do not, and keep today's text.
- **SDK support.** Whether `mcp>=2.3,<2.4` already passes `_meta` on tools and resources and
  `structuredContent` on results is checked first (task 1.1). If it does not, the change waits for an SDK
  release rather than patching the SDK.

## Open questions

- The default for `mcp_apps` once the card is proven: stay off, or turn on in the next minor.
