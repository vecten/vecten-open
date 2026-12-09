# mcp/access-control Specification

## Purpose
Authorization by group: groups map to warehouse roles, admins grant Ossie datasets and convention schemas to groups, the default group reads the modelled layers, each connector declares who may read what it lands, and a per-group column deny list keeps unwanted columns out of what the agent sees.

## Requirements

### Requirement: A group maps to one warehouse role
Groups SHALL be the unit of authorization. Each group MUST map to exactly one warehouse role, and every person's warehouse user SHALL hold the roles of the groups the person belongs to.

#### Scenario: Person added to a group
- **WHEN** an admin adds a person to a group
- **THEN** the person's warehouse user is granted that group's warehouse role
- **AND** the person's next query can read what the role can read

#### Scenario: Person removed from a group
- **WHEN** an admin removes a person from a group
- **THEN** the group's warehouse role is revoked from the person's warehouse user

### Requirement: Group roles in a shared Snowflake account
With a shared Snowflake account a group's warehouse role SHALL be the group's role name followed by the environment's suffix, created and owned by the environment's `provisioner`, and the default group SHALL map to the environment's `analyst` role. The state database SHALL keep the names without the suffix, and the server SHALL append the suffix whenever it names a Snowflake role or user. A grant SHALL never target a role of another environment.

#### Scenario: Same group in two environments
- **WHEN** an admin creates the group `finance` in `dev` and in `prod` of a project whose environments share an account
- **THEN** the roles `FINANCE_ACME_DEV` and `FINANCE_ACME_PROD` exist, and a member of `dev`'s `finance` reads nothing in `ACME_PROD`

#### Scenario: Default group
- **WHEN** a person is provisioned in `dev` with a shared account and no group assigned
- **THEN** the person's Snowflake user holds `ANALYST_ACME_DEV`, and `mcp_state` records the default group's role as `analyst`

### Requirement: Default group maps to the analyst role
The deployment's default group SHALL map to the `analyst` warehouse role, which the bootstrap creates in a full deployment and the admin's printed script creates over an existing warehouse. Further groups SHALL map to roles the `provisioner` creates, named after the group unless the admin names the role when creating the group. A role name SHALL pass the same identifier checks as a group name and MUST NOT start with `admin_`, `svc_`, `pg_` or `p_`. When a role of the chosen name already exists, creation SHALL be refused naming both ways out: another role name, or binding the existing role.

#### Scenario: First person provisioned
- **WHEN** a person is provisioned with no group assigned
- **THEN** the person belongs to the default group
- **AND** the person's warehouse user holds `analyst`

#### Scenario: New group
- **WHEN** an admin creates the group `finance`
- **THEN** the provisioner creates a `finance` warehouse role and the group maps to it

#### Scenario: Group named like an existing role
- **WHEN** an admin creates the group `finance` and a role `finance` already exists in the warehouse
- **THEN** creation is refused, and the message names `--role` and `vecten group bind`
- **AND** `vecten group add finance --role fin_readers` creates the group with the role `fin_readers`

### Requirement: Dataset grants become warehouse SELECT grants
An admin SHALL grant Ossie datasets to groups, and the server SHALL translate each grant into `GRANT SELECT` on the dataset's source for the group's warehouse role. Revoking the grant MUST revoke the warehouse grant.

#### Scenario: Granting a dataset to a group
- **WHEN** an admin grants the `orders` dataset to the `sales` group
- **THEN** the `sales` warehouse role holds `SELECT` on the source of `orders`

#### Scenario: Revoking
- **WHEN** the grant is revoked
- **THEN** the `sales` warehouse role no longer holds `SELECT` on that source

### Requirement: Grants are desired state, reconciled
Dataset, schema and area grants SHALL be stored in `mcp_state` as desired state. The server SHALL reconcile the warehouse against it on a schedule, fifteen minutes by default, on every model swap and, on Postgres, whenever the dbt DAG records a finished build. Reconciliation SHALL re-issue every desired grant. It SHALL also read the read grants each managed role actually holds and revoke those the state does not hold: `USAGE` on a schema, and current and future `SELECT` on any relation kind, in the convention schemas, `raw_<source>` schemas and areas of the environment's database. Managed roles are `analyst` and every role in the provisioner registry. A grant on any other schema or database, or to a role the server does not manage, MUST NOT be touched. Every grant added or revoked SHALL be logged and listed in access health. The setting `reconcile_drift` SHALL accept `revoke`, the default, and `report`, which lists the grants it would revoke without revoking them. A state database created by an earlier release SHALL start with `report` once, so an upgrade revokes nothing before an admin has read the drift; an admin's later choice SHALL stand. The dbt project MUST NOT declare dbt `grants`, because they would revoke what the server grants.

#### Scenario: Table rebuilt by dbt
- **WHEN** dbt rebuilds the `orders` mart on Postgres and the `sales` role loses `SELECT` on it
- **THEN** the reconciliation that follows the recorded build restores the grant without admin action

#### Scenario: Reconcile on demand
- **WHEN** an admin runs the reconcile operation on the admin API
- **THEN** every grant in the state database is present in the warehouse when it returns
- **AND** no managed role holds a read grant in scope that the state does not hold

#### Scenario: Grant restored by an older deploy
- **WHEN** the state no longer holds the default group's `marts` grant and `analyst` holds `USAGE` and future `SELECT` on `marts`
- **THEN** the next reconciliation revokes them and access health lists both revocations

#### Scenario: Hand-made grant outside the scope
- **WHEN** an administrator has granted `analyst` `SELECT` on a table in a schema named `reference`
- **THEN** reconciliation leaves that grant in place

#### Scenario: Report only
- **WHEN** `reconcile_drift` is `report` and a group role holds a read grant the state does not hold
- **THEN** the grant stays, and access health lists it as drift

#### Scenario: Future grants on two relation kinds
- **WHEN** `reconcile_drift` is `report` and `analyst` holds future `SELECT` on tables and on views in `marts`, which the state does not hold
- **THEN** access health lists two drift entries, each naming its object kind
- **AND** `vecten issues` lists two issues with distinct ids, titled with the kind, as in `FUTURE SELECT on views in marts`
- **AND** once `reconcile_drift` is `revoke`, the next reconciliation revokes both and access health lists each revocation with its kind

### Requirement: Refused grants say why
Each grant or revoke the warehouse refuses SHALL be logged with its group, target and the warehouse's error, and the last reconciliation's failures SHALL be readable from the admin API as access health. A grant refused on the admin API SHALL answer with the warehouse's reason.

#### Scenario: Grant refused by the warehouse
- **WHEN** reconciliation re-issues a dataset grant and Snowflake's grant procedure refuses its target role
- **THEN** the log names the group, the dataset and Snowflake's message, and access health lists the failure until a reconciliation applies it

### Requirement: The warehouse is the only enforcement point
Access to data SHALL be enforced by the warehouse through the person's warehouse user. Row filters and column masking defined in the warehouse MUST apply unchanged because every query runs as the person; the server SHALL NOT re-implement them.

#### Scenario: Warehouse row policy applies
- **WHEN** the warehouse has a row-level policy limiting a person to one region and the person runs `sql-exec` on that table
- **THEN** the result contains only that region's rows
- **AND** the server added no filter of its own

### Requirement: Per-group column deny list
The server SHALL keep a per-group list of denied columns. A column denied for any of a person's groups MUST be omitted from `describe`, `search` and the metric compiler for that person. The audit still names it, as the `mcp/audit` spec states, and redacts the values compared with it.

#### Scenario: Denied column in describe and search
- **WHEN** `email` on `customers` is denied for the `analysts` group and an analyst calls `describe` or searches for "email"
- **THEN** the `email` field does not appear in the response

#### Scenario: Denied column requested from the compiler
- **WHEN** an analyst passes a denied column as a dimension or filter field to `query_metrics`
- **THEN** the tool refuses with reason `unknown_field`

### Requirement: Deny list hides but does not enforce
The deny list SHALL NOT be presented as a security boundary. A denied column that the warehouse still allows SHALL remain selectable through `sql-exec`, and the documentation and panel MUST state that the warehouse is the enforcement point.

#### Scenario: Denied column selected through agent SQL
- **WHEN** a person selects a denied column directly through `sql-exec` and the warehouse permits it
- **THEN** the query succeeds
- **AND** the audit row's column list names the denied column

### Requirement: Grants and deny lists live in the state database
Group definitions, dataset grants and deny lists SHALL be stored in the state database and MUST NOT be written into the Ossie model.

#### Scenario: Model reload after a grant change
- **WHEN** an admin changes grants and the model is then reloaded from git
- **THEN** the grants are unchanged by the reload

### Requirement: Schema grants beside dataset grants
An admin SHALL be able to grant a group a whole convention schema, `raw_<source>`, `staging`, `snapshots`, `core` or `marts`, and the server SHALL translate the grant into `USAGE` on the schema, `SELECT` on every relation in it, and a default or future grant so relations created later are covered. Revoking the grant MUST revoke all three. The grant SHALL be available from the admin panel and `vecten grant --schema`, both over the admin API, and never as an MCP tool.

#### Scenario: Granting core to a group
- **WHEN** an admin grants the `core` schema to the `sales` group
- **THEN** the `sales` warehouse role can read every table in `core`
- **AND** a table dbt creates in `core` on the next run is readable without a further grant

#### Scenario: Granting a connector's raw schema
- **WHEN** an admin grants `raw_hubspot` to the `sales` group
- **THEN** the `sales` warehouse role can read the raw HubSpot tables and no other raw schema

### Requirement: The default group reads the modelled layers
The default group SHALL be granted the `core` and `marts` schemas as schema grants, recorded once in `mcp_state` when the server first starts and applied by its first reconciliation. When `mcp` is a component, no deploy, ship or setup script SHALL grant `analyst` anything on `core` or `marts`, so the state database is the only owner and a revoke holds. `raw_<source>`, `staging`, `snapshots` and areas MUST NOT be granted to any group by default.

#### Scenario: First person asks beyond the metrics
- **WHEN** a person in the default group runs `sql-exec` against a `core` table
- **THEN** the query succeeds
- **AND** the same person's query against `raw_hubspot` is refused by the warehouse

#### Scenario: Revoke survives a deploy
- **WHEN** an admin revokes `marts` from the default group, and `deploy`, `ship` and the provisioner script then run
- **THEN** `analyst` holds no grant on `marts`
- **AND** a mart rebuilt by dbt afterwards is not readable by `analyst`

### Requirement: Connector access is declared when the connector is added
Each connector declaration in `vecten.toml` SHALL carry an `access.groups` list naming the groups that may read its `raw_<source>` schema. When the list is absent, `next` SHALL report an `ask` item for it, resolved by `vecten answer`.

#### Scenario: Connector added without an access answer
- **WHEN** `connector add hubspot` has rendered the connector and `access.groups` is not set
- **THEN** `next` reports an `ask` item asking which groups may read the HubSpot raw data, with the existing groups listed and `default` offered

### Requirement: Declared connector access seeds the state database
After deploy, `next` SHALL report a `command` item that applies each connector's `access.groups` with `vecten grant --schema raw_<source>`, creating a named group through `vecten group` first when it does not exist. Grants applied this way are ordinary schema grants in the state database, which the declaration seeds and MUST NOT overwrite.

#### Scenario: Access applied after deploy
- **WHEN** the deployment is up and `hubspot` declares `access.groups = ["sales"]` and no `sales` group exists yet
- **THEN** `next` reports a `command` item that creates `sales` and grants it `raw_hubspot`
- **AND** the item disappears once the grant is recorded in the state database

#### Scenario: Declaration and panel disagree
- **WHEN** an admin later revokes `raw_hubspot` from `sales` in the panel
- **THEN** the revocation stands and `next` does not re-apply the declaration

### Requirement: Restricted areas are closed until granted
A restricted area declared in `vecten.toml` SHALL include `core_<area>` and `marts_<area>`. It SHALL also include `staging_<area>` and `snapshots_<area>` when `restricted_source_layers = true`. No role SHALL hold a read grant in an area until an admin grants the area to a group. An area grant SHALL be a schema grant on the schemas in the area, applied and revoked together, from the admin panel and `vecten grant --area <area>`. Each schema SHALL get its own schema-level future grant, so a relation dbt creates or replaces in the area is readable by the granted groups and by no one else. dbt creates a schema only when a model lands in it, so an area grant SHALL cover the area's schemas the warehouse can find, be recorded whole, and name the schemas it waits for; reconciliation SHALL grant a waiting schema once it is found. The state SHALL record which of an area's schemas were granted. Revoking or rolling back an area grant SHALL revoke only those, so a schema that only ever waited leaves the record with no revoke; a record without that list SHALL count every schema it names as granted. An area revoke SHALL attempt each held schema. A refused revoke SHALL keep its retry record on Snowflake even if no grant is visible. On Postgres a dropped object takes its grants with it. A schema or dataset grant on a missing object SHALL be refused, naming it.

#### Scenario: Restricted mart rebuilt
- **WHEN** `finance` is granted the area `finance` and dbt rebuilds `marts_finance.finance_revenue` with `CREATE OR REPLACE`
- **THEN** members of `finance` can read the rebuilt table
- **AND** a person only in the default group is refused by the warehouse, with no reconciliation having run in between

#### Scenario: Area built before any grant
- **WHEN** dbt creates `marts_payroll` for a declared area that no group has been granted
- **THEN** no group's role can read anything in it

#### Scenario: Marts-only area
- **WHEN** an admin runs `vecten grant --area finance --group finance` and the warehouse has `marts_finance` but no `core_finance`
- **THEN** the grant is recorded, `finance` can read `marts_finance`, and the command names `core_finance` as waiting
- **AND** the first reconciliation after dbt creates `core_finance` grants it to `finance`

#### Scenario: Revoke of an area whose schema only waited
- **WHEN** the `finance` area grant is revoked while `core_finance` has never been found
- **THEN** only `marts_finance` is revoked, the revoke completes, and no reconciliation lists a failed revoke on `core_finance`

#### Scenario: Revoke the warehouse refuses
- **WHEN** the `finance` area grant is revoked and Snowflake refuses the revoke on `core_finance`, which was granted, because the schema is gone or the procedure's owner cannot see it
- **THEN** the MCP also attempts the revoke on every other held schema and reports each unresolved failure
- **AND** the applied record stays until the warehouse confirms that all requested revocations are complete

#### Scenario: Grant of an undeclared area
- **WHEN** an admin runs `vecten grant --area hr --group people` and `vecten.toml` declares no area `hr`
- **THEN** the grant is refused naming the missing `[areas.hr]` entry

### Requirement: Area access is declared with the area
Each `[areas.<name>]` entry in `vecten.toml` SHALL carry an `access.groups` list naming the groups that may read the area. When the list is absent, `next` SHALL report an `ask` item for it, resolved by `vecten answer`.

#### Scenario: Area declared without an access answer
- **WHEN** `[areas.finance]` is added with no `access.groups`
- **THEN** `next` reports an `ask` item asking which groups may read the `finance` area, listing the existing groups

### Requirement: Declared area access seeds the state database
After deploy, `next` SHALL report a `command` item that applies an area's `access.groups` with `vecten grant --area <name>`, creating a named group first when it does not exist. Grants applied this way are ordinary area grants in the state database, which the declaration seeds and MUST NOT overwrite.

#### Scenario: Access applied after deploy
- **WHEN** the deployment is up and `[areas.finance]` declares `access.groups = ["finance"]` and no `finance` group exists yet
- **THEN** `next` reports a `command` item that creates `finance` and grants it the `finance` area
- **AND** the item disappears once the grant is recorded in the state database

#### Scenario: Declaration and panel disagree
- **WHEN** an admin revokes the `finance` area from the `finance` group in the panel
- **THEN** the revocation stands and `next` does not re-apply the declaration

### Requirement: A group binds an existing role
An admin SHALL be able to bind an existing warehouse role to a group, which keeps its own provisioner-owned role. The server SHALL print the statement that grants the existing role to the group's role (on Snowflake `GRANT ROLE <existing> TO ROLE <group role>`, on Postgres `GRANT <existing> TO <group role> WITH INHERIT TRUE`) for an administrator to run, and SHALL record the binding once it finds the grant in place. Access health SHALL report a recorded binding whose grant is missing.

#### Scenario: Binding a finance role
- **WHEN** an admin binds `FINANCE_ANALYST` to the group `finance` and the administrator runs the printed statement
- **THEN** a member of `finance` can read what `FINANCE_ANALYST` reads

#### Scenario: Binding removed outside the server
- **WHEN** an administrator revokes `FINANCE_ANALYST` from the group's role
- **THEN** the next reconciliation lists the missing binding in access health

### Requirement: The server never manages a bound role
The server MUST NOT own, grant, alter or drop a bound role, and MUST NOT target it with a dataset, schema or area grant or with drift revocation. Deleting the group SHALL drop only the group's own role.

#### Scenario: Provisioner untouched by a binding
- **WHEN** `FINANCE_ANALYST` is bound to the group `finance`
- **THEN** `SHOW GRANTS TO ROLE PROVISIONER` shows no grant on `FINANCE_ANALYST`

#### Scenario: Group deleted
- **WHEN** the group `finance` with a bound role is deleted
- **THEN** the group's role is dropped and `FINANCE_ANALYST` still exists with its grants

### Requirement: Read grants cover every relation kind
A schema, area or dataset grant SHALL cover every relation kind that can hold a model: on Snowflake tables, views, materialized views, dynamic tables, external tables and Iceberg tables, each with its current and future grants; on Postgres tables, partitioned tables, views, materialized views and foreign tables. A grant the warehouse refuses for one kind SHALL be reported in access health with the warehouse's message.

#### Scenario: Dynamic table mart
- **WHEN** a group is granted `marts` and dbt builds a mart as a dynamic table
- **THEN** the group's role can read it without a further grant

#### Scenario: An optional relation kind refuses revocation

- **WHEN** the procedure cannot revoke a current or future relation-kind grant and the owner sees no remaining grant
- **THEN** the area or schema revoke remains pending and reports the refused statement

#### Scenario: Dataset grant on a materialized view
- **WHEN** an admin grants a dataset whose source is a materialized view
- **THEN** the group's role holds `SELECT` on that materialized view

### Requirement: Relations no model builds are reported
dbt does not drop a relation it stops building, so a model moved into an area or renamed leaves its old relation readable by whoever reads the schema. Each reconciliation SHALL read the relations in `core`, `marts` and the schemas of every declared area from the warehouse's catalog, on Snowflake through the access procedures and on Postgres from `pg_class`, and SHALL compare them with the relations the dbt DAG recorded for its last green build that left no node out. Access health SHALL list each relation the record does not name, with its kind and the statement that drops it: `DROP TABLE`, `DROP VIEW`, `DROP MATERIALIZED VIEW`, `DROP DYNAMIC TABLE`, `DROP EXTERNAL TABLE` or `DROP ICEBERG TABLE` on Snowflake, and `DROP TABLE`, `DROP VIEW`, `DROP MATERIALIZED VIEW` or `DROP FOREIGN TABLE` on Postgres. `vecten issues` SHALL list each as an `ask` issue whose resolution gives that statement. The server MUST NOT drop a relation. It SHALL list none while no build has recorded its relations, or while a build that finished after the record, narrowed or red, may have made relations the record does not name. `staging`, `snapshots`, `raw_<source>` schemas and schemas named like an undeclared area are not compared. On Snowflake the listing needs the access procedures of version 6; with an older install the server lists none, and access health names `vecten mcp provisioner-script`. A listing the warehouse refuses SHALL be reported in access health with the warehouse's message.

#### Scenario: Old copy after a move into an area
- **WHEN** the `finance_revenue` mart has moved from `marts` to `marts_finance` and the dbt DAG's next build, green and with no node left out, has finished
- **THEN** access health lists `marts.finance_revenue` as a table, and `vecten issues` lists one `ask` issue whose resolution gives `DROP TABLE` on it
- **AND** the server drops nothing, and once an administrator runs the statement the next reconciliation lists it no more

#### Scenario: No build has recorded its relations
- **WHEN** the deployment was upgraded and the dbt DAG has not yet finished a green build that leaves no node out
- **THEN** access health lists no relation, whatever `core`, `marts` and the areas hold

#### Scenario: Narrowed build after the record
- **WHEN** a manual run of the dbt DAG with `select` builds a new mart after the last recorded build
- **THEN** access health lists no relation until the next green build that leaves no node out

#### Scenario: Schemas outside the comparison
- **WHEN** `staging` holds a view no model builds
- **THEN** access health does not list it

#### Scenario: Older access procedures on Snowflake
- **WHEN** the installed access procedures report version 5
- **THEN** area grants and drift revocation work, no relation is listed, and access health names `vecten mcp provisioner-script`

### Requirement: Verify a shared-account binding's role hierarchy

In a shared Snowflake account the server SHALL verify a candidate's current and future grants
through its role hierarchy before binding or confirming it. It SHALL refuse a binding that reaches
a project environment role or a sibling environment's database, or whose grants it cannot verify.

Shared accounts require procedure version 8 to verify bindings.

#### Scenario: A role inherits the account-wide PUBLIC baseline

- **WHEN** every protected grant in the listing comes exclusively through the PUBLIC role
- **THEN** the binding check accepts the role
- **AND** the same grant reached through an explicit candidate membership is checked

#### Scenario: An inherited role can read another environment

- **WHEN** a candidate role for a dev group inherits a grant on the project's production database
- **THEN** binding is refused and the candidate is not recorded

#### Scenario: Grants change after confirmation

- **WHEN** a recorded binding acquires access to another environment
- **THEN** reconciliation identifies the group, bound role and reason in access health
- **AND** a successful check after the administrator corrects the grant clears the finding

#### Scenario: Visibility is incomplete

- **WHEN** the procedure owner lacks the account privilege to inspect all grants
- **THEN** binding and confirmation are refused and reconciliation reports affected bindings

### Requirement: Confirm the role named by the operator

When the CLI confirms a pending group binding, the server SHALL check the requested role matches the recorded role and verify its current warehouse grants before recording confirmation.

#### Scenario: The pending role has changed

- **WHEN** an administrator confirms a group binding and supplies a different role from the one currently recorded
- **THEN** the server refuses the request and leaves the binding unchanged.

#### Scenario: Confirm before binding

- **WHEN** an administrator confirms a named role before creating its binding
- **THEN** the server refuses and names the bind command to run first.

#### Scenario: The warehouse takes time to check the binding

- **WHEN** the CLI waits for a bind or confirmation response
- **THEN** it allows five minutes for the read while the API continues serving other requests
- **AND** if the read times out, it directs the operator to list groups in that environment
  to check whether the server completed the request.

#### Scenario: Other administration during a binding check

- **WHEN** an administrator grants, revokes or changes a group while a binding check is waiting
  on the warehouse
- **THEN** that request waits for the check to finish, and the server keeps answering every
  other request meanwhile.
