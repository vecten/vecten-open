## ADDED Requirements

### Requirement: BigQuery queries run as a federated person

On BigQuery the server SHALL sign a short-lived ID token for the principal, whose subject is the warehouse name and whose `groups` are the roles of the principal's groups and `vecten`, SHALL exchange it at Google's token service through the environment's workforce pool, and SHALL run the query with the access token it gets. The pool's session SHALL be 900 seconds, the shortest Google allows. Tokens SHALL stay in the server's memory, SHALL be kept per principal, and MUST NOT be logged, stored or returned. No Google account SHALL be needed, and nothing SHALL be created in Google for a person.

The keys the server publishes for the pool SHALL carry only `kty`, `n`, `e`, `kid`, `alg` and `use`, because Google refuses a key set with other fields. BigQuery's job history and the audit log name the person in `principal_subject`; the email fields are empty, and the documentation SHALL say so.

#### Scenario: BigQuery job names the person

- **WHEN** Jane runs `query_metrics` on a BigQuery deployment
- **THEN** the job's `principal_subject` ends in `/subject/jane_doe`, and no job of the server's own identity ran the query

#### Scenario: No access on BigQuery

- **WHEN** a person whose groups hold no grant on `marts` asks for a metric in it
- **THEN** BigQuery refuses the query, and the tool says that the warehouse refused it

#### Scenario: Service on BigQuery

- **WHEN** the service principal `reporting` runs a query
- **THEN** BigQuery sees the subject `svc_reporting`

### Requirement: Losing access on BigQuery

When a person's groups change, or the person is disabled or deleted, the server SHALL drop the person's token before it answers the admin, so the next query through the server carries the new groups or is refused. A token that has left the server keeps its groups until it expires, up to about 16 minutes after it was issued, and the documentation SHALL state that window.

The server SHALL hold no role on the workforce pool, because such a role could change whom the pool trusts. Deleting a person SHALL therefore print the command with which an administrator of the pool deletes the person's subject, which ends a token already issued within about a minute. Google keeps the name of a deleted subject for 30 days and refuses it, so adding a person of that name again SHALL print the command that restores the subject.

#### Scenario: Person removed from a group on BigQuery

- **WHEN** an admin removes Jane from `finance` and Jane asks again for a metric only `finance` may read
- **THEN** the server signs a new token without `finance`, and BigQuery refuses the query

#### Scenario: Person disabled on BigQuery

- **WHEN** an admin disables Jane while a query of Jane's is running
- **THEN** the server cancels the job, drops the token, and refuses Jane's next call without asking Google

#### Scenario: Person deleted on BigQuery

- **WHEN** an admin deletes Jane
- **THEN** the answer names the command that deletes the subject `jane_doe` and says what it changes

#### Scenario: Name used again

- **WHEN** Jane is added again within 30 days of the subject's deletion
- **THEN** the answer names the command that restores the subject, and says that sign-in to BigQuery fails until it has run

### Requirement: No adoption and no bound roles on BigQuery

BigQuery has no user or role that exists before Vecten names it. `vecten user add --adopt` and `vecten group bind` SHALL be refused on BigQuery, saying why and naming `vecten group add` and `vecten grant` instead.

#### Scenario: Adoption refused

- **WHEN** `vecten user add --adopt` runs on a BigQuery deployment
- **THEN** it is refused, and no principal is recorded

#### Scenario: Binding refused

- **WHEN** an admin binds an existing role to a group on a BigQuery deployment
- **THEN** it is refused, and the message names `vecten grant`

## MODIFIED Requirements

### Requirement: Service principals get their own warehouse identity
Each service principal SHALL have one warehouse user named `svc_<name>`, reached the same way as a person's: impersonated on Postgres, a `TYPE = SERVICE` user with a server-minted token on Snowflake, a subject of the workforce pool on BigQuery. It MUST NOT share a warehouse user with any person or other service.

#### Scenario: Service principal provisioned
- **WHEN** an admin creates the service principal `reporting`
- **THEN** a warehouse user `svc_reporting` exists with no credential set by the server
- **AND** its queries run as `svc_reporting`

### Requirement: Connections are pooled per principal and never shared
The server SHALL keep a small connection pool per principal with an idle timeout. A connection opened for one principal MUST NOT serve a query for another: on Postgres a pooled connection carries `SET ROLE` for exactly one principal for its lifetime, on Snowflake it carries exactly one principal's token. BigQuery has no connection to pool: there each request SHALL carry the token of the principal who made the call.

#### Scenario: Two people query concurrently
- **WHEN** two people run tool calls at the same time
- **THEN** each query runs on a connection bound to its own person
- **AND** an idle pool is closed after the idle timeout

### Requirement: No per-principal warehouse secret exists
The server SHALL hold no password, key or long-lived token for any principal's warehouse user. The only warehouse secrets the server holds are the `provisioner` credential, which on BigQuery is the host's own Google identity or the operator's credential, on Postgres the `impersonator` credential, and the signing key of its own OAuth server, each stored in the environment's secrets store under `mcp/`. None of them MUST be stored in `mcp_state`, logged, or included in any tool response or panel page.

#### Scenario: Inspecting the secrets store
- **WHEN** the secrets store is listed after principals have been provisioned
- **THEN** it holds no entry per principal

#### Scenario: Inspecting the state database
- **WHEN** `mcp_state` is read directly after principals have been provisioned
- **THEN** it contains no warehouse password, key or token material

### Requirement: Provisioning credential is held permanently and scoped tightly
The server SHALL hold one provisioning credential for the `provisioner` role, stored in the secrets store, except on BigQuery, where it is the server's own Google identity as "Provisioner scope on BigQuery" states. Its permitted grants are the identity contract's set, where the roles it may hold `ADMIN` on are those in the provisioner registry in `mcp_state`, which records every role the provisioner created or an admin granted it for adoption. Over an existing warehouse the admin creates it from the script `vecten mcp provisioner-script` prints.

#### Scenario: Provisioner grants the per-session membership
- **WHEN** a person's session opens on Postgres
- **THEN** the provisioner grants `impersonator` membership in the person's role using the `ADMIN OPTION` it holds on every role it created or was granted

#### Scenario: Provisioning credential in use
- **WHEN** the server creates, adopts, disables or deletes a principal's warehouse user
- **THEN** it does so with the provisioning credential and no human step

#### Scenario: Impersonation is never done with the provisioning credential
- **WHEN** a principal's query is issued on Postgres
- **THEN** the connection was opened as `impersonator`, never as `provisioner`

#### Scenario: Existing warehouse
- **WHEN** the deployment is MCP-only over a warehouse the bootstrap did not create
- **THEN** `vecten mcp provisioner-script` prints the script that creates `provisioner`, `analyst` and `impersonator` with exactly these grants for the admin to run
