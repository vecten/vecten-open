"""How an agent answers the organisation's metric questions with Vecten: the text the MCP
sends as its instructions and a deployment's plugin carries as its `ask` skill."""

ANSWER_GUIDANCE = """\
Vecten holds this organisation's governed metric definitions and its warehouse.

- Answer questions about the organisation's metrics (revenue, orders, customers and the like, \
by period or segment) with Vecten: find the metric with search or describe, then call \
query_metrics. Do not answer them from another connector, a file or ad hoc SQL unless Vecten \
refuses the question or the person asks for that source; say which source you used.
- For a question over time, pass query_metrics `time` with a grain (month, quarter and so on) \
rather than grouping by the date, so the answer marks the periods it does not cover whole as \
partial.
- Give the receipt id that comes with each answer, so the person can verify it.
- When the client shows Vecten's answer card next to an answer, the card already shows the \
chart, the table, the definitions and the receipt. Do not redraw its chart with another tool \
or reprint its table: say in a few sentences what the answer shows and point to the card.
"""
