## ADDED Requirements

### Requirement: The server tells the agent how to answer with it

The server SHALL return `instructions` in its `initialize` result, the same text for every
client. They SHALL say that Vecten holds the organisation's governed metric definitions; that
a question about the organisation's metrics is answered with `search`, `describe` and
`query_metrics`, and not from another connector, a file or ad hoc SQL unless Vecten refuses it
or the person asks for that source; that a question over time is asked with `time` and a
grain, so the answer marks the periods it does not cover whole; that an answer's receipt id is
given with it; and that when the client shows Vecten's answer card the agent neither redraws its chart with another
tool nor reprints its table, but says what the answer shows and points to the card.

#### Scenario: Any client connects

- **WHEN** a client sends `initialize`
- **THEN** the result's `instructions` name `query_metrics` as the way to answer metric questions and ask for the receipt id

#### Scenario: Question over time

- **WHEN** a client reads the instructions
- **THEN** they ask for `time` with a grain on any question over time

#### Scenario: Client that shows the answer card

- **WHEN** a client that declared MCP Apps support reads the instructions
- **THEN** they tell it not to redraw the card's chart or reprint its table

### Requirement: query_metrics says which questions it answers

`query_metrics`'s description SHALL name the questions it answers, questions about the
organisation's metrics such as revenue or orders by period or segment, so an agent that loads
tools on demand finds it by the question. `search`, `describe` and `query_metrics` SHALL carry
`_meta["anthropic/alwaysLoad"]: true`, so a client that honours it loads them at the start of a
session instead of on demand; no other tool SHALL carry it.

#### Scenario: Tool listed

- **WHEN** a client lists tools
- **THEN** `query_metrics`'s description says it answers questions about the organisation's metrics from the governed definitions

#### Scenario: Answering tools load up front

- **WHEN** a client lists tools
- **THEN** `search`, `describe` and `query_metrics` carry `_meta["anthropic/alwaysLoad"]: true` and no other tool does
