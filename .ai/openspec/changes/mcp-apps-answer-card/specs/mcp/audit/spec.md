## ADDED Requirements

### Requirement: Request chain links a card query to its answer

An `answer_card_query` audit row SHALL carry the request chain id of the row its
`parent_receipt` names, so the answer and every card query that changed it read as one
request.

#### Scenario: Two card queries after one answer

- **WHEN** a person regroups an answer and then changes its grain from the card
- **THEN** the audit holds three rows with one request chain id: the `query_metrics` call and two `answer_card_query` calls
