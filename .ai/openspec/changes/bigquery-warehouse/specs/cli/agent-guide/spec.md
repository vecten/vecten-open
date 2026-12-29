## MODIFIED Requirements

### Requirement: Intake branches on the warehouse answer

When `has_warehouse` is no, `next` SHALL set `components` to both and ask, in order: sources to connect or start empty; `warehouse` ("Should the warehouse be Postgres, run for you, or a Snowflake account or BigQuery project you already have?", default `postgres`); the project name (`name`); how many people and agents will use the warehouse. When it is yes, `next` SHALL set `components` to `mcp` only and ask `warehouse_url`, from which it takes `warehouse`, then the project name, then users.

#### Scenario: No warehouse yet

- **WHEN** the human answers no to `has_warehouse`
- **THEN** the next items are the sources question, then the warehouse question, then the project name question, then the users question
- **AND** after the users answer the only item is `init`

#### Scenario: Existing warehouse

- **WHEN** the human answers yes to `has_warehouse`
- **THEN** the next item asks for `warehouse_url`, the one after it asks for the project name, and the one after that asks for users
- **AND** the sources and warehouse questions are never reported

#### Scenario: Laptop trial without accounts

- **WHEN** a human with no cloud account, no domain and no GitHub account completes the local intake
- **THEN** `init` renders the project and `up` runs it on the laptop with none of those accounts
