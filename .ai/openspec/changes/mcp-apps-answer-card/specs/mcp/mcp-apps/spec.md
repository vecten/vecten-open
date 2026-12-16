## ADDED Requirements

### Requirement: The mcp_apps setting switches apps on

The server SHALL offer MCP Apps only while the `mcp_apps` setting is `true`. It defaults to
`false`. While it is `false`, no tool carries `_meta.ui`, no `ui://` resource is listed or
readable, and `answer_card_query` is neither listed nor callable.

#### Scenario: Setting off

- **WHEN** `mcp_apps` is `false` and a person lists tools and resources
- **THEN** `query_metrics` and `sql-exec` carry no `_meta.ui`, no `ui://` resource is listed, and `answer_card_query` is absent

#### Scenario: Setting switched on

- **WHEN** an admin sets `mcp_apps` to `true`
- **THEN** sessions that list tools afterwards see `_meta.ui.resourceUri` of `ui://vecten/answer-card` on `query_metrics` and `sql-exec`

### Requirement: Query tools return structured content

While `mcp_apps` is on, `query_metrics` and `sql-exec` SHALL return their response body as
`structuredContent` as well as the text content they return today, including on refusals
and errors. The text content SHALL be unchanged, so the model reads the same rows as before.

#### Scenario: Compiled answer

- **WHEN** a `query_metrics` request compiles and runs
- **THEN** `structuredContent` holds the rows, columns, SQL, definitions, additivity, `rows_may` and receipt
- **AND** the text content is identical to the response with `mcp_apps` off

#### Scenario: Client without app support

- **WHEN** a client that did not declare `io.modelcontextprotocol/ui` calls `query_metrics`
- **THEN** it receives the same text content as with `mcp_apps` off

### Requirement: The answer card resource

The server SHALL serve `ui://vecten/answer-card` with MIME type `text/html;profile=mcp-app`
from a file shipped in the `vecten-mcp` wheel. The resource SHALL declare a content security
policy with no connect, resource, frame or base-URI domains, and the document SHALL load
nothing from any origin. While `mcp_apps` is on, the resource SHALL be listed and readable by
every authenticated principal who can call a tool that points at it (`query_metrics` or
`sql-exec`), and by no one else: to anyone else it reads as an unknown resource.

#### Scenario: Reading the resource

- **WHEN** a person reads `ui://vecten/answer-card`
- **THEN** the result is the shipped HTML with MIME type `text/html;profile=mcp-app` and a CSP naming no external domain

#### Scenario: Every declared resource exists

- **WHEN** the server starts
- **THEN** every `_meta.ui.resourceUri` on a registered tool resolves to a shipped resource, or startup fails naming the tool and the URI

### Requirement: answer_card_query re-queries an answer

`answer_card_query` SHALL accept a `query_metrics` request plus `parent_receipt`, and SHALL
compile and run it exactly as `query_metrics` does: same identity, row cap, timeout, deny
policy, refusals and receipt. Its `_meta.ui.visibility` SHALL be `["app"]`. The server SHALL
list it, and answer a call to it, only while `mcp_apps` is on and only for an app client: a
request that declares `io.modelcontextprotocol/ui` in its own capabilities, or one from a
signed-in session whose `initialize` declared it. To any other request it is a tool that is not
available, and a call says that answer panels are not available to the client.

#### Scenario: Change of grain

- **WHEN** the card calls `answer_card_query` with the original request at grain `quarter` and the original receipt as `parent_receipt`
- **THEN** the response is what `query_metrics` returns for that request, with a new receipt

#### Scenario: Another principal's receipt

- **WHEN** `parent_receipt` names a receipt of a different principal, an unknown id or one past retention
- **THEN** the call is refused with reason `invalid_parent_receipt` before any warehouse connection opens, and the refusal is audited

#### Scenario: Client without app support

- **WHEN** a client that did not declare the extension lists tools
- **THEN** `answer_card_query` is absent

#### Scenario: Client that declared the extension at initialize

- **WHEN** a client's `initialize` declares `io.modelcontextprotocol/ui` and its later requests in the same signed-in session carry no capabilities
- **THEN** those requests list `answer_card_query` and get structured content, while another session of the same person that did not declare it does not

### Requirement: The card shows only server-produced figures

The answer card SHALL display only values present in a server response. It MUST NOT compute
totals, subtotals, averages or any other aggregate of loaded rows. Value-axis tick labels are
the one exception: they are round scale values the card chooses, not data. The card SHALL draw
them as axis marks only, apart from the data and hidden from assistive technology, and never as
data labels; every data value it shows, in labels, tooltips and the table, SHALL remain exactly
a server-returned value. It SHALL offer a stacked
or summed chart only for metrics whose `rows_may` includes `sum_across_dimensions`, and for
metrics with `sum_across_non_time` only across non-time dimensions. A change of grouping or
grain SHALL be an `answer_card_query` call.

#### Scenario: Ratio metric

- **WHEN** the card shows `product_share`, marked `non_additive`
- **THEN** it offers a table and an unstacked line or bar chart, and no stacked view or total row

#### Scenario: Axis ticks

- **WHEN** a line chart of revenue between 6 331.00 and 30 426.00 is drawn
- **THEN** its value axis reads `0`, `10k`, `20k`, `30k`, `40k` as axis marks, and no data label or tooltip shows a figure the server did not return

#### Scenario: Regrouping

- **WHEN** the person changes the grouping from `country` to `region`
- **THEN** the card calls `answer_card_query` and renders that response with its receipt, not a regrouping of the loaded rows

### Requirement: The card charts only what it can place truthfully

The card SHALL take the time column from the request's time dimension, matching a column by
its full or unqualified name, and SHALL guess it from the values only when it has no request.
It MUST NOT stack a `sum_across_non_time` metric unless the time column is known from the
request and is the x axis. It SHALL leave out of the chart any value that is not a plain
decimal and, on a time axis, any row without a date, and SHALL say in a note how many rows it
left out. A line SHALL break where a series has no value for a period. The card SHALL draw no
chart for a result cut by the row limit, or for more than six series, and SHALL say why. It
SHALL keep the server's row order in the table and bars, ordering only a time axis by time.
Bars and stacks SHALL start from a drawn zero line. A line chart SHALL include 0 when its
values reach or cross 0 or spread over more than a sixth of their largest size, and otherwise
SHALL zoom to round bounds and say that its scale does not start at 0. The card SHALL draw a
faint gridline at each value tick and a stronger zero line. It SHALL draw a period named in
`time.partial_periods` as partial: a dashed line into it, outlined bars and segments, and an
asterisk on its axis label explained under the chart. At month grain the card MAY show a
served date such as `2026-10-01` as `Oct 2026`.

#### Scenario: Semi-additive metric without a known time column

- **WHEN** the card shows a `semi_additive` metric and no request names its time dimension
- **THEN** it offers no stacked view and says that it cannot tell which column is time

#### Scenario: Missing values

- **WHEN** one row's value is NULL and another's is `1,234.50`
- **THEN** neither is drawn, the line breaks there, and a note says `2 values not charted: no number`

#### Scenario: Result cut by the row limit

- **WHEN** the rows returned reach the query's `LIMIT`
- **THEN** the card shows the table and the limit notice, and says the chart is hidden because the result is cut

#### Scenario: Ranked rows

- **WHEN** the server returns countries ordered by revenue, highest first
- **THEN** the table and the bars keep that order

#### Scenario: Small move on a large value

- **WHEN** a line chart's values move about 2% around 50 000
- **THEN** its axis runs from 49k to 51k and a note says the scale does not start at 0

#### Scenario: Wide range

- **WHEN** a line chart's values run from 6 331.00 to 30 426.00
- **THEN** its axis starts at 0 and no scale note is shown

#### Scenario: Partial month in the chart

- **WHEN** `time.partial_periods` holds `2026-12-01` at month grain
- **THEN** each line into Dec 2026 is dashed, its stacked segments are outlined, its axis label reads `Dec 2026*`, and the tooltip there says "partial"

### Requirement: The card's charts name their series and show values on demand

The card SHALL name each series in a line chart at its line end when there are at most four
series whose names fit and the card is at least 560 px wide, tying a name moved off its line
end to it with a leader line, and SHALL otherwise show a key above the plot in the order the
marks sit. A stacked chart SHALL stack its series by served total, the largest at the bottom,
and SHALL show a key in stack order, top first; the totals only order the stack and are never
shown. A series' colour SHALL follow its name, whatever its place. Key swatches SHALL mirror the mark
and key text SHALL be set in text ink, so colour is never the only key. Pointing at, tapping or
dragging across a chart SHALL show one tooltip, built from text only and kept inside the frame,
that lists each series' served value, followed by the metric's `column_info` unit when one is
declared, with its name at the nearest period or bar. The chart SHALL
be one tab stop with an accessible name; the arrow keys, Home and End SHALL move between periods
or bars, and Escape SHALL hide the tooltip.

#### Scenario: Hovering a period

- **WHEN** the person points at Nov 2026 on a line chart of four countries
- **THEN** a crosshair marks Nov 2026 and a tooltip lists each country's served value for Nov 2026, highest first, digits grouped

#### Scenario: Unit in the tooltip

- **WHEN** `column_info` gives `net_revenue` the unit `EUR` and the person points at a period where Poland's served value is `1032.50`
- **THEN** the tooltip line reads `1 032.50 EUR Poland`

#### Scenario: Stack order

- **WHEN** a stacked chart's served totals are 900 for `web`, 300 for `app` and 600 for `store`
- **THEN** `web` sits at the bottom, then `store`, then `app`, and the key reads app, store, web

#### Scenario: Keyboard

- **WHEN** the person tabs to the chart and presses Left, then Escape
- **THEN** the tooltip shows the latest period, then the one before it, then hides

#### Scenario: Six series on a narrow card

- **WHEN** a line chart has six series on a 420 px card
- **THEN** a key above the plot names all six without overlap, ordered as the line ends sit

### Requirement: The card presents the answer as the server describes it

When the answer carries them, the answer card SHALL take the time column and grain from
`time`, column headings from `column_info` labels with the unit in brackets (the column name
otherwise, and as the heading's title), whether the result was cut from `limit_reached` and
`row_limit`, and a refusal's explanation from `message`. It SHALL name the periods in
`time.partial_periods` with `time.as_of` and mark their rows. It SHALL fall back to its own
reading only for an answer without these keys, and it SHALL group a printed figure's digits
without changing any digit. Copying from the card SHALL put each figure on the clipboard, as
plain text and as HTML, with the grouping separator removed and every digit unchanged. The
regrouping controls SHALL name a dimension by its `column_info` label, the column name
otherwise. Without a grain from `time` or the request, the card MAY label two
or more served periods that all start a month as months; that reading SHALL change only the
labels, never claim a grain or call a period partial, and the card SHALL then say that the
answer names no grain, so it cannot tell whether the last period is complete.

#### Scenario: Partial month

- **WHEN** the answer's `time.partial_periods` holds `2026-12-01` at month grain with `as_of` `2026-12-12T09:30:00+00:00`
- **THEN** the card says Dec 2026 is not over yet as of 2026-12-12 09:30 UTC and marks its rows

#### Scenario: Month starts without a grain

- **WHEN** an answer grouped by `order_month` without a grain serves `2026-10-01`, `2026-11-01` and `2026-12-01`
- **THEN** the chart's axis and subtitle read Oct 2026 to Dec 2026, the subtitle names no grain, no period is called partial, a note says the answer names no grain so the card cannot tell whether the last period is complete, and the table shows the dates as served

#### Scenario: Copying figures

- **WHEN** the person selects a table row showing `1 032.50` and copies it
- **THEN** the clipboard's text and HTML hold `1032.50`

#### Scenario: Labelled dimension

- **WHEN** `column_info` labels `country` "Country" and the answer is grouped by it
- **THEN** the regrouping chip reads "Country" and its button says "Stop grouping by Country"

#### Scenario: Labelled metric

- **WHEN** `column_info` labels `net_revenue` "Net revenue" with unit `EUR`
- **THEN** the table heading and the chart heading read "Net revenue (EUR)"

### Requirement: The card offers the answer as a chart or a table

The answer card SHALL offer one switch in the chart's title row, right of the title (wrapping
below it where the row is too narrow), with the views it can show truthfully: Lines over a time axis or Bars otherwise, Stacked only where stacking is allowed,
and Table, which shows every served row. The chart view SHALL be on at first when the card can
draw a chart, the Table view otherwise; then the switch SHALL say why there is no chart. The
switch SHALL be a labelled group of buttons that say which view is on. The chart's title SHALL
name the charted metric and the dimensions it is split by with the server's labels, above the
chart, with the time column, the periods served and the grain beneath it when known; with several metrics,
the metric picker SHALL sit in the title.

#### Scenario: Chart first

- **WHEN** the card renders an answer it can chart
- **THEN** the switch offers the chart view and Table, the chart is on show, and the table is hidden until the person picks Table

#### Scenario: Table only

- **WHEN** the card cannot chart an answer, because it was cut by the row limit, has more than six series or holds no numbers
- **THEN** the Table view is on, the chart view cannot be picked, and the switch says why

#### Scenario: Titled chart

- **WHEN** `column_info` labels `net_revenue` "Net revenue" with unit `EUR` and `country` "Country"
- **THEN** the chart's title reads "Net revenue (EUR) by Country"

### Requirement: The card shows provenance

The answer card SHALL show the receipt id, the model commit, the definitions used and the
query that ran, together behind one disclosure at the end of the answer, closed at first, so
they never stand between the person and the chart. Inside it, the query sits in its own
disclosure named "Used query" that says the query's type ("SQL") next to the statement. A
refusal SHALL show its reason and context and no rows. A result cut by the row cap SHALL say
so.

#### Scenario: Receipt shown

- **WHEN** the card renders a compiled answer and the person opens "How this was answered"
- **THEN** it shows the receipt id and model commit from that response's `receipt`, the definitions and the "Used query" disclosure

#### Scenario: Provenance closed at first

- **WHEN** the card renders a compiled answer
- **THEN** the definitions, the query and the receipt are inside the closed disclosure, after the chart and before "Report a wrong answer"

### Requirement: The card reports a wrong answer through report_feedback

The answer card SHALL let the person send a report by choosing one of the five feedback
categories and writing what they expected. It SHALL call `report_feedback` with
`raised_by: "user"`, the question, the text of what was returned, and as `tool_calls` the
original call and every `answer_card_query` call that followed it, at most 20. Each field
SHALL have a visible label, and the form SHALL say that the report includes the question, the
answer shown and the calls behind it.

#### Scenario: Report from the card

- **WHEN** the person flags an answer as `wrong definition` and writes "Revenue excluding refunds"
- **THEN** the card calls `report_feedback` with those values and `raised_by: "user"`, shows the returned report id, and offers to report another wrong answer

### Requirement: The card renders content as untrusted text

The answer card SHALL render questions, cell values, column names, descriptions and
`ai_context` as text only. It MUST NOT insert them as markup, evaluate them, or build links
from them.

#### Scenario: Markup in a cell

- **WHEN** a cell holds `<img src=x onerror=alert(1)>`
- **THEN** the card shows that string as text and runs no script

### Requirement: The card keeps the model informed

After each `answer_card_query` that returns an answer, the answer card SHALL update the
model's context with one line naming the new request and its receipt id. A change the server
refuses or fails SHALL leave the answer on show, say why next to the controls, and leave the
model's context unchanged, since a refused receipt holds no figures. Under the question the
card SHALL always say which answer is on show: the original or the changed request, and SHALL
announce it to screen readers with its receipt id. A call the host does not answer within 30 seconds SHALL count as failed. If the
host does not accept the context update, the card SHALL tell the person to mention the
receipt id on show.

#### Scenario: Re-query summary

- **WHEN** the person changes the grain to `quarter` and the call returns
- **THEN** the card sends `ui/update-model-context` naming the metric, dimensions, grain and new receipt id

#### Scenario: Refused change

- **WHEN** the person stops grouping by `order_month` and the server refuses the change with `unknown_field`
- **THEN** the card keeps the answer and receipt on show, shows the reason and its context, and sends no `ui/update-model-context`

#### Scenario: Host that never answers

- **WHEN** the person changes the grain and the host sends no reply within 30 seconds
- **THEN** the card keeps the answer on show, says the server did not answer, and enables the controls again

#### Scenario: Context update refused

- **WHEN** a change returns an answer and the host answers `ui/update-model-context` with an error
- **THEN** the card says the chat was not told and names the receipt id on show
