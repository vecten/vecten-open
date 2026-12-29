## ADDED Requirements

### Requirement: Grants on BigQuery

On BigQuery a schema or area grant SHALL be a reader entry for the group's principal set in the dataset's access list, which covers tables created later, and a dataset grant SHALL be a Data Viewer binding on the source table or view. The server SHALL set both through Google's API and SHALL send the version of the list it read, so that a change made in between is never overwritten; it SHALL read again and repeat when the version has moved. Reconciliation SHALL read both kinds back, and SHALL count as drift only entries for groups of the environment's own pool. An entry for anyone else SHALL be left in place.

A grant on `raw_<source>` SHALL be refused while the connector's `access.groups` names no group, saying to name the group there and run `vecten deploy`, because until then the server has no right on that dataset. After the declaration, `next` SHALL offer the deploy before the grant.

Google applies a grant or a revoke with a delay, usually seconds and at times minutes. The answer to a grant SHALL say so, and the server SHALL NOT report the change as failed because a query disagrees within that time.

#### Scenario: Granting marts on BigQuery

- **WHEN** an admin grants `marts` to `sales` and dbt then creates a new mart
- **THEN** a member of `sales` reads the new mart with no further grant

#### Scenario: Raw dataset nobody declared

- **WHEN** an admin grants `raw_hubspot` to `sales` while `access.groups` of `hubspot` is empty
- **THEN** the grant is refused, `mcp_state` records none, and the message names `access.groups` and `vecten deploy`

#### Scenario: Entry of someone else

- **WHEN** a data owner has given a Google group read access to `marts` by hand
- **THEN** reconciliation leaves the entry in place and does not list it as drift

#### Scenario: Two writers of one access list

- **WHEN** `deploy` changes the access list of `marts` between the server's read and its write
- **THEN** the server's write is refused, and it reads the list again and applies its change to the new one

#### Scenario: Rebuild on BigQuery

- **WHEN** dbt rebuilds a mart with `--full-refresh`
- **THEN** a binding on that table is still there without a reconciliation

## MODIFIED Requirements

### Requirement: A group maps to one warehouse role
Groups SHALL be the unit of authorization. Each group MUST map to exactly one warehouse role, and every person's warehouse user SHALL hold the roles of the groups the person belongs to. On BigQuery the role is a name carried in the person's token, and nothing is created in the warehouse for it.

#### Scenario: Person added to a group
- **WHEN** an admin adds a person to a group
- **THEN** the person's warehouse user is granted that group's warehouse role
- **AND** the person's next query can read what the role can read

#### Scenario: Person removed from a group
- **WHEN** an admin removes a person from a group
- **THEN** the group's warehouse role is revoked from the person's warehouse user

### Requirement: Schema grants beside dataset grants
An admin SHALL be able to grant a group a whole convention schema, `raw_<source>`, `staging`, `snapshots`, `core` or `marts`, and the server SHALL translate the grant into `USAGE` on the schema, `SELECT` on every relation in it, and a default or future grant so relations created later are covered. Revoking the grant MUST revoke all three. On BigQuery the grant is one entry in the dataset's access list, as "Grants on BigQuery" states. The grant SHALL be available from the admin panel and `vecten grant --schema`, both over the admin API, and never as an MCP tool.

#### Scenario: Granting core to a group
- **WHEN** an admin grants the `core` schema to the `sales` group
- **THEN** the `sales` warehouse role can read every table in `core`
- **AND** a table dbt creates in `core` on the next run is readable without a further grant

#### Scenario: Granting a connector's raw schema
- **WHEN** an admin grants `raw_hubspot` to the `sales` group
- **THEN** the `sales` warehouse role can read the raw HubSpot tables and no other raw schema
