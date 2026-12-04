## ADDED Requirements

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
With a shared account the provisioner SHALL also hold `APPLY` on its environment’s
authentication policy. The grant procedures SHALL refuse a target outside the environment’s
role suffix. Startup SHALL check current and future grants against the environment’s names.

#### Scenario: Provisioner reaching another environment

- **WHEN** `dev`'s MCP starts with a shared account and `PROVISIONER_ACME_DEV` holds USAGE on the database `ACME_PROD`
- **THEN** it refuses to start, naming the grant

#### Scenario: Grant to another environment's role

- **WHEN** `dev`'s `READ_GRANT` is called with the target `FINANCE_ACME_PROD`
- **THEN** it refuses the target before checking ownership, and no grant changes
