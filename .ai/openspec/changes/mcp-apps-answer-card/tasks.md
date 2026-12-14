# Tasks

Each task starts with a failing test.

## 0. Claude Code route

- [ ] 0.1 Spike: (a) the receipt-scoped panel page on the MCP host behind the sign-in gate, opened from a link in a Claude Code CLI session; (b) a Vecten plugin mod rendering `ui://vecten/answer-card` in the VS Code extension and relaying tool calls. Record which works, and the decision, in design.md; add the chosen route's requirements to the spec before task 1

## 1. Server

- [x] 1.1 Check that `mcp>=2.3,<2.4` passes `_meta` on tools and resources, `structuredContent` on results, and the client's declared extensions at initialize; if not, stop and record which SDK release is needed
- [x] 1.2 `mcp_apps` setting: default, range check, access event
- [x] 1.3 Structured content on `query_metrics` and `sql-exec`, with text content byte-identical to `mcp_apps` off
- [x] 1.4 Resource registry: `ui://vecten/answer-card` from the wheel, CSP metadata, group filtering, listed only while `mcp_apps` is on, startup check that every declared URI resolves
- [x] 1.5 `answer_card_query`: parent receipt ownership check, same compile path as `query_metrics`, `["app"]` visibility, listed only while `mcp_apps` is on and for clients whose request declares the extension
- [x] 1.6 Audit: card queries inherit the parent's request chain id
- [x] 1.7 App clients on the older handshake: remember a session's declared extension from `initialize`; a refused app-only tool says panels are unavailable to the client

## 2. Answer card

- [x] 2.1 Single-file HTML under `vecten_mcp/assets/panels/answer-card.html`: table, inline-SVG line and bar charts, receipt, definitions, SQL disclosure, refusal and row-cap states
- [x] 2.2 Views offered per additivity class; no client-side aggregates
- [x] 2.3 Regroup and regrain controls calling `answer_card_query`; `ui/update-model-context` after each
- [x] 2.4 Wrong-answer form calling `report_feedback` with the original call and follow-ups
- [x] 2.5 Text-only rendering of every server value

## 3. Proof and docs

- [ ] 3.1 Browser-tier test: a fake host page that loads the resource, sends a tool result, and asserts the views per additivity class, the re-query call, the report call and the escaping of markup in cells
- [x] 3.2 Integration test through the authenticated MCP endpoint: listings with the setting off and on, with and without the client extension
- [x] 3.3 Docs: `docs/mcp-apps.md`, the setting in `docs/mcp-tools.md`, the glossary entry, and in `SECURITY.md` why a sandboxed app frame is acceptable when the admin panel loads no scripts
- [ ] 3.4 Manual check in claude.ai and Claude Desktop against a laptop stack **[deploy]**
