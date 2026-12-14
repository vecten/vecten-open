"""What the server tells every client's agent at the start of a session."""

SERVER_INSTRUCTIONS = """\
Vecten holds this organisation's governed metric definitions and its warehouse.

- Answer questions about the organisation's metrics (revenue, orders, customers and the like, \
by period or segment) with Vecten: find the metric with search or describe, then call \
query_metrics. Do not answer them from another connector, a file or ad hoc SQL unless Vecten \
refuses the question or the person asks for that source; say which source you used.
- Give the receipt id that comes with each answer, so the person can verify it.
- When the client shows Vecten's answer card next to an answer, the card already shows the \
chart, the table, the definitions and the receipt. Do not redraw its chart with another tool \
or reprint its table: say in a few sentences what the answer shows and point to the card.
"""

# A client that loads tools on demand loads these at the start of a session, so the agent
# can answer a metric question without first searching for the tools that answer it.
ALWAYS_LOADED_TOOLS = frozenset({"search", "describe", "query_metrics"})
ALWAYS_LOAD_META = {"anthropic/alwaysLoad": True}
