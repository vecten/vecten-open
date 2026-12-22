## MODIFIED Requirements

### Requirement: Vecten Open is the complete product

Vecten Open SHALL include both components, deployment to AWS, Scaleway, Azure and Google Cloud, password and OIDC login, per-person warehouse identity, audit, usage analytics, the feedback loop, the admin panel and admin tools, every skill, the Ossie generator and the dbt importer. The open code MUST contain no licence key check and no telemetry.

#### Scenario: Fresh open install

- **WHEN** the open packages are deployed with no extension installed
- **THEN** every listed feature works

#### Scenario: Code inspection for gating

- **WHEN** the open repository is searched for licence key checks, feature flags that disable listed features, or outbound telemetry
- **THEN** none is found
