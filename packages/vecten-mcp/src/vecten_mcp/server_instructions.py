"""What the server tells every client's agent at the start of a session."""

from vecten_shared.agent_guidance import ANSWER_GUIDANCE

SERVER_INSTRUCTIONS = ANSWER_GUIDANCE

# A client that loads tools on demand loads these at the start of a session, so the agent
# can answer a metric question without first searching for the tools that answer it.
ALWAYS_LOADED_TOOLS = frozenset({"search", "describe", "query_metrics"})
ALWAYS_LOAD_META = {"anthropic/alwaysLoad": True}
