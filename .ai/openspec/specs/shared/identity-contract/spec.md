# shared/identity-contract Specification

## Purpose
The warehouse naming and role conventions the `platform` and `mcp` components both follow, so that one human is one principal keyed on their login identity and one warehouse account, and every account's creator is unambiguous. The Airflow UI is outside this contract: it sits behind the platform's own authentication, which the `platform/platform-stack` spec defines.

## Requirements

### Requirement: One principal per human, keyed on login identity

Every human SHALL be exactly one principal, keyed on the identity backend's issuer and subject, or on the email address under the password backend, and carrying email, display name, warehouse name and an admin flag. The `mcp` component SHALL create the warehouse account, or adopt an existing account of that name when it is bound to no other principal, and the person and every agent acting for them SHALL use it.

#### Scenario: New person

- **WHEN** an admin adds Jane Doe with her email and no account `jane_doe` exists
- **THEN** a principal keyed on her login identity exists and the `mcp` component creates `jane_doe` in the warehouse

### Requirement: Warehouse name derived by one transliteration

The warehouse name SHALL be derived once from the display name: lower-case ASCII, non-ASCII letters mapped to their base letters, one underscore between first and last name, truncated to fit the 63-byte Postgres limit, with a numeric suffix on collision. An admin MAY override it at creation.

#### Scenario: Two people with one name

- **WHEN** a second Jan Kowalski is added while `jan_kowalski` is bound to the first
- **THEN** the second gets `jan_kowalski_2` and the admin is told

#### Scenario: Diacritics

- **WHEN** Łukasz Żółć is added
- **THEN** his warehouse name is `lukasz_zolc` on Postgres and `LUKASZ_ZOLC` as Snowflake reports it

#### Scenario: Existing account

- **WHEN** an admin adds Jane Doe and `jane_doe` already exists and is bound to no principal
- **THEN** the `mcp` component shows that the account exists, with its roles and last login, and adopts it only on the admin's confirmation

#### Scenario: Account bound to someone else

- **WHEN** an admin adds a person whose derived name is already bound to another principal
- **THEN** the request is refused naming the other principal, and no adoption is offered

#### Scenario: Agent acting for a person

- **WHEN** a person's Claude Desktop and Claude Code sessions both run queries
- **THEN** the warehouse enforces every query as `jane_doe` and the audit names the same principal

### Requirement: Admin warehouse accounts

A human admin's warehouse administration account SHALL be named `admin_<firstname>`, SHALL be created by `vecten user add-admin <firstname>` over the master credential, and MUST NOT be created, held or used by the `mcp` component. It is for direct warehouse work only. Being an MCP admin is a flag on the principal, never a warehouse role or a group.

#### Scenario: Admin created

- **WHEN** `vecten user add-admin jane` runs
- **THEN** `admin_jane` exists in the warehouse with administrative rights
- **AND** the `mcp` component holds no credential for it

#### Scenario: Admin also uses the MCP

- **WHEN** Jane is an MCP admin and asks a question through the MCP
- **THEN** the query runs as `jane_doe`, never as `admin_jane`

#### Scenario: Admin flag has no warehouse footprint

- **WHEN** a principal's admin flag is set
- **THEN** no warehouse role or grant changes

### Requirement: Service principals

An independent agent or service SHALL have a warehouse account named `svc_<name>`, created by the `mcp` component, and SHALL authenticate to the MCP with the client credentials grant.

#### Scenario: Dashboard host

- **WHEN** an admin creates a service principal `dashboards`
- **THEN** the warehouse holds `svc_dashboards`
- **AND** a client authenticating with its client credentials runs queries as `svc_dashboards`

### Requirement: The contract's names on Snowflake

On Snowflake the roles and accounts this contract names, `analyst`, `loader`, `provisioner`, a group's role and a principal's warehouse account, SHALL be the objects whose names the `shared/deploy` spec's "One source for Snowflake names" derives for the environment. The warehouse name a principal is given SHALL still be derived as "Warehouse name derived by one transliteration" states, and the reserved prefixes SHALL apply to it; with a shared account the Snowflake user SHALL be that name followed by the environment's suffix.

#### Scenario: Person in a shared account

- **WHEN** Jane Doe is added in environment `dev` of project `acme` with a shared account
- **THEN** her warehouse name is `jane_doe`, and her Snowflake user is `JANE_DOE_ACME_DEV`

#### Scenario: Two environments, one person

- **WHEN** Jane Doe is added in `dev` and in `prod` of a project whose environments share an account
- **THEN** two Snowflake users exist, `JANE_DOE_ACME_DEV` and `JANE_DOE_ACME_PROD`, each holding only its environment's roles

### Requirement: Provisioner privileges are confined to its Snowflake environment

The privileges in the “Provisioner scope on Snowflake” requirement of `shared/identity-contract`
SHALL apply to the roles, procedures, database and warehouse of the selected environment.
The provisioner SHALL own the users and roles it creates and hold USAGE on the
environment’s database, warehouse and protected procedures, including `SOURCE_EXISTS` and
`READ_GRANTS`. A shared account also requires USAGE on `CHECK_BINDING` and `APPLY` on the
environment’s authentication policy. The grant procedures SHALL refuse a target outside the environment’s
role suffix. Startup SHALL check current and future grants against the environment’s names.

#### Scenario: Provisioner reaching another environment

- **WHEN** `dev`'s MCP starts with a shared account and `PROVISIONER_ACME_DEV` holds USAGE on the database `ACME_PROD`
- **THEN** it refuses to start, naming the grant

#### Scenario: Grant to another environment's role

- **WHEN** `dev`'s `READ_GRANT` is called with the target `FINANCE_ACME_PROD`
- **THEN** it refuses the target before checking ownership, and no grant changes

### Requirement: Platform roles

The `loader` role SHALL be created by the `platform` deploy for Airflow, dlt and dbt. It MUST NOT be an MCP principal and MUST NOT appear in the `mcp` component's users or groups.

#### Scenario: Loader absent from the MCP

- **WHEN** an admin lists users and groups in the `mcp` component
- **THEN** `loader` is not among them

### Requirement: Analyst role is the default group's role

The `analyst` role SHALL be created by the setup script `ship` runs, or by the script `vecten mcp provisioner-script` prints for an existing warehouse, and the `mcp` component's default group SHALL map to it. When `mcp` is a component, neither script SHALL grant `analyst` any privilege on a schema or relation. Its reads come from the default group's grants in `mcp_state`, which the `mcp` component applies.

#### Scenario: First person provisioned

- **WHEN** a person is added to the default group
- **THEN** their warehouse account holds the `analyst` role

#### Scenario: Existing warehouse

- **WHEN** an MCP-only project is deployed over an existing warehouse
- **THEN** the printed script creates `analyst`, `provisioner` and, on Postgres, `impersonator`, plus the bounded grant helpers described below
- **AND** it grants `analyst` no privilege on `core` or `marts`

#### Scenario: Script rerun

- **WHEN** an administrator reruns the provisioner script after the default group's `marts` grant was revoked
- **THEN** `analyst` still holds no grant on `marts`

### Requirement: Provisioner scope

On Postgres the `provisioner` role SHALL hold `CREATEROLE`, `ADMIN` on `analyst` and on every role recorded in the provisioner registry in `mcp_state`, and, through default privileges set by the owner of the dbt schemas, `USAGE` on `core` and `marts` and `SELECT WITH GRANT OPTION` on their tables, plus USAGE on the protected `vecten_access` schema, SELECT without grant option on its helper registry, and EXECUTE on the registered owner functions, and nothing else. The `mcp` component MUST refuse to start when the provisioner holds anything outside that set.

The administrator-installed PostgreSQL helpers SHALL run as the corresponding object owner
with a fixed safe search path and SHALL restrict changes to USAGE, SELECT on tables,
partitioned tables, views, materialized views and foreign tables, and owner default SELECT
within their fixed schema. That schema is a convention schema, a `raw_<source>` schema, or a
schema matching `core_<area>` or `marts_<area>`. Source-layer helpers SHALL grant access to `staging_<area>` and `snapshots_<area>` only for opted-in areas and SHALL still permit outstanding revokes after an opt-out. Targets SHALL be nonprivileged NOLOGIN reader
roles with bounded provisioner ADMIN, and never a role named `reader`. The registry and helper
schema MUST NOT be writable by managed roles or PUBLIC. New schemas or creator roles SHALL
require setup to be rerun; reconciliation MUST reject missing owner coverage before changing
grants. The managed setup SQL SHALL create the schemas of every area `vecten.toml` declares,
as `loader`, before it installs the helpers.

#### Scenario: Future table without owner membership

- **WHEN** a schema read grant is applied to a managed group and a registered creator later creates a table
- **THEN** the group can read the table, while provisioner holds no owner-role membership
- **AND** revocation removes existing and future SELECT from that group

#### Scenario: Correct scope

- **WHEN** the `mcp` component starts with a provisioner whose grants match the registry and the stated set
- **THEN** it serves traffic

#### Scenario: Creator ADMIN on its own roles

- **WHEN** the provisioner created `sales` and `jane_doe` and holds `ADMIN` on both
- **THEN** the startup check passes because both are in the registry

#### Scenario: Widened scope

- **WHEN** the provisioner is found at startup to hold `SUPERUSER`, `ACCOUNTADMIN`, or `ADMIN` on a role the registry does not name
- **THEN** the `mcp` component fails to start and names the offending grant

#### Scenario: Area declared before the first build

- **WHEN** `[areas.finance]` is declared and the next ship runs its setup SQL on a managed Postgres
- **THEN** `core_finance` and `marts_finance` exist, owned by `loader`, and each has a helper before dbt builds into it

### Requirement: Provisioner scope on Snowflake

On Snowflake the `provisioner` SHALL be a custom role holding `CREATE USER` and `CREATE ROLE` on the account, ownership of the roles and users it creates, and grant option on `analyst` and on `SELECT` over core/marts, plus USAGE on the protected `VECTEN_ACCESS` schema and its `READ_GRANT`, `READ_GRANTS` and `SOURCE_EXISTS` procedures. The provisioner SHALL also have USAGE on the environment's database and warehouse. In a shared account it SHALL have APPLY on its own authentication policy and USAGE on its `CHECK_BINDING` procedure. The provisioner MUST hold no other privileges. Startup SHALL check privileges against the environment’s role and object names. The administrator-owned `READ_GRANT` procedure SHALL limit operations to `USAGE` and `SELECT` grants in the configured database. It SHALL cover tables, views, materialized views, dynamic tables, external tables and Iceberg tables. The schema SHALL be a convention schema, a `RAW_<SOURCE>` schema, or one matching `^(CORE|MARTS)_[A-Z][A-Z0-9]*$`. The procedure SHALL also accept the staging and snapshots schemas of opted-in areas for grants, and permit revokes after an opt-out. It SHALL accept as target only the environment’s analyst role or a role owned by its provisioner, and never `READER`. On shared accounts a target SHALL also match the environment’s role suffix. Once the target and schema pass those checks, a grant whose USAGE ON SCHEMA statement fails SHALL answer `absent`, having granted nothing on the schema, when `INFORMATION_SCHEMA` does not list the schema to the procedure's owner; that view lists only what the owner may use, so the schema may also be there and invisible, and the grant waits. A revoke SHALL never answer `absent`: it SHALL keep a failed revoke pending even when the role shows no remaining read grants. A revoke on a relation the owner cannot list SHALL try every relation kind. A grant failure after schema USAGE succeeds SHALL be reported so the partially granted schema can be revoked. The administrator-owned `READ_GRANTS` procedure SHALL return the read grants and schema-level future grants that one such target holds in the configured database, and change nothing. Called with no target, it SHALL return every relation in `CORE`, `MARTS` and the schemas matching `^(CORE|MARTS)_[A-Z][A-Z0-9]*$` of the configured database that `INFORMATION_SCHEMA` lists to its owner, each with its schema, name and the object type a `DROP` names, and change nothing. Neither procedure SHALL delegate MANAGE GRANTS or ownership to provisioner. Each procedure SHALL report a version. The `mcp` component SHALL refuse area grants and drift revocation while the installed version is older than 5, and SHALL list no relation that no model builds while it is older than 6; while it is older than its own, access health SHALL name `vecten mcp provisioner-script`. Startup checks SHALL include future grants.

#### Scenario: Snowflake provisioner checked

- **WHEN** the `mcp` component starts against Snowflake
- **THEN** it verifies the provisioner's grants against this set and refuses to start on any addition

#### Scenario: Procedure older than the server

- **WHEN** the `mcp` component starts and `READ_GRANT` reports a version older than 5
- **THEN** existing dataset and schema grants keep reconciling
- **AND** an area grant is refused, and access health names `vecten mcp provisioner-script` as the fix

#### Scenario: Procedure of version 5

- **WHEN** the `mcp` component runs against procedures that report version 5
- **THEN** area grants and drift revocation work, no relation that no model builds is listed, and access health names `vecten mcp provisioner-script`

#### Scenario: Listing the modelled relations

- **WHEN** `READ_GRANTS` is called with no target, and the database holds a table in `MARTS`, a dynamic table in `MARTS_FINANCE` and a view in `STAGING`
- **THEN** it returns the table as `TABLE` and the dynamic table as `DYNAMIC TABLE`, and not the view
- **AND** it runs no statement that changes a grant or an object

#### Scenario: Schema not created yet

- **WHEN** `READ_GRANT` grants on `CORE_FINANCE` and the database has no such schema
- **THEN** it answers `absent` and grants nothing on it

#### Scenario: Revoke on a schema or table the owner cannot see

- **WHEN** `READ_GRANT` revokes on `CORE_FINANCE`, or on a table in it, and `INFORMATION_SCHEMA` does not list it to the procedure's owner
- **THEN** it attempts the revoke and checks a refusal against the role's grants
- **AND** a refused revoke stays pending even when no grants are visible, so reconciliation retries it after an UNDROP
- **AND** a failure to read the grants is reported alongside the original refusal

#### Scenario: Target outside the bound

- **WHEN** `READ_GRANT` is called for a role that `PROVISIONER` does not own, such as a role bound to a group
- **THEN** it refuses and changes nothing

### Requirement: Warehouse secrets the server holds

The server SHALL hold no per-principal warehouse secret. The environment's secrets store SHALL hold `mcp/provisioner`, on Postgres `mcp/impersonator`, and the OAuth signing key at `mcp/signing_key`, and nothing else for the `mcp` component's warehouse access. Each SHALL be rotated on a schedule.

#### Scenario: State database inspected

- **WHEN** `mcp_state` is read directly after people have been provisioned
- **THEN** it contains no password, key or token material

#### Scenario: Secrets store listed

- **WHEN** the secrets store is listed after people have been provisioned
- **THEN** no entry is named after a person

### Requirement: Reserved name prefixes

The `mcp` component SHALL refuse to create a human principal whose warehouse name starts with `admin_` or `svc_`, and SHALL require the `svc_` prefix on every service principal.

#### Scenario: Human named like an admin

- **WHEN** an admin tries to add a human whose derived name would be `admin_jane`
- **THEN** the request is refused naming the reserved prefix

#### Scenario: Service without prefix

- **WHEN** a service principal is requested with a name that lacks `svc_`
- **THEN** the component applies the prefix and reports the resulting name
