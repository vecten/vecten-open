## MODIFIED Requirements

### Requirement: deploy from the laptop dispatches CI

Outside GitHub Actions, `deploy --env <env>` SHALL dispatch the repository's apply workflow for the environment, follow the run, report its outcome only when GitHub supplies a completed conclusion, and on success record the deployed commit under `[environments.<env>]` in `vecten.toml`. It SHALL refuse, naming `bootstrap --env <env>`, when the environment has not been bootstrapped.

#### Scenario: Full deploy

- **WHEN** `deploy --env prod` is run from the laptop after `bootstrap --env prod`
- **THEN** the apply workflow runs on GitHub and cloud resources exist for `prod`
- **AND** each component is on its host with its profile running
- **AND** `airflow.<domain>` and `mcp.<domain>` answer for the components present

#### Scenario: Not bootstrapped

- **WHEN** `deploy --env prod` is run before `bootstrap --env prod`
- **THEN** the command exits non-zero and names `bootstrap --env prod`

#### Scenario: Plan only

- **WHEN** `deploy --env prod --plan-only` is run
- **THEN** a plan is shown and no resources are created or changed

#### Scenario: Unknown environment

- **WHEN** `deploy --env nosuch` is run and `deploy/envs/nosuch.tfvars` does not exist
- **THEN** the command exits non-zero and names the missing environment file

#### Scenario: An apply has no confirmed outcome

- **WHEN** the watch ends and GitHub reports an unfinished run or cannot provide its result
- **THEN** the CLI exits 3 with the run URL and a command to resume watching that run
- **AND** it preserves the local deploy facts and explains how to record them after success.
