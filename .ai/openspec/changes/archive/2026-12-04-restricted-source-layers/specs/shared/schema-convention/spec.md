## ADDED Requirements

### Requirement: Opt-in staging and snapshots for an area

An area with `restricted_source_layers = true` SHALL also own `staging_<area>` and `snapshots_<area>`. Project authors place models and snapshots explicitly using dbt schema configuration. Staging metadata and snapshot naming rules still apply. An area grant SHALL include those schemas only while the area opts in. Shared staging and snapshots remain independently grantable. Areas without this opt-in keep their core and marts schemas.

#### Scenario: Public staging alongside private ledger history

- **WHEN** a group holds a grant on shared staging and another holds the opted-in finance area
- **THEN** the area group alone can read ledger rows placed in the finance staging and snapshots schemas

#### Scenario: Confirm the installed Snowflake source areas

- **WHEN** an environment has the procedures its layout requires (7 for fixed names, 8 for a shared account) and no opted-in areas
- **THEN** next requires no administrator rerun for source areas
- **WHEN** the configured area list differs from the list last confirmed for version 9
- **THEN** next names the provisioner command until the new list is confirmed, and expanding an area preserves the group's existing core and mart reads

#### Scenario: Retry a revoke after opting out

- **WHEN** an area opts out and a source-layer revoke fails
- **THEN** the failed revoke is retried and the group retains its core and mart reads

#### Scenario: Reinstall PostgreSQL helpers after opting out

- **WHEN** the administrator reinstalls helpers after removing an area from the opted-in list
- **THEN** existing helpers for that area’s staging and snapshot schemas can revoke outstanding reads and refuse new grants

## MODIFIED Requirements

### Requirement: Versioned convention document in every project

Every rendered project SHALL contain `docs/schema-convention.md` stating the convention version it follows (version 3, which adds opt-in restricted staging and snapshots to version 2) and the pinned Apache Ossie spec version. The document SHALL change only by a version bump. Projects following versions 1 or 2 SHALL retain their schema layout when they leave restricted source layers disabled.

#### Scenario: Document present after init

- **WHEN** a project is rendered
- **THEN** `docs/schema-convention.md` exists and names convention version 3
- **AND** it names the Ossie spec version this repository pins

#### Scenario: Version 1 project after the upgrade

- **WHEN** a project built under version 1, with no area declared, runs the version 3 tests
- **THEN** every convention test passes

#### Scenario: Existing restricted area after the upgrade

- **WHEN** a version 2 project with a finance area upgrades and leaves `restricted_source_layers` unset
- **THEN** its area grant still covers `core_finance` and `marts_finance`, and its staging models and snapshots remain in their shared schemas
