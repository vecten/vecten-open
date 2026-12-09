# platform/dbt-modelling Specification

## Purpose
The dbt project every rendered platform carries: which warehouse adapters it runs on, its layered layout, its dialect neutrality, the pass-through command, the credential-free local build harness and the generated Ossie datasets it leaves behind.

## Requirements

### Requirement: Adapter follows the warehouse choice

The rendered dbt project SHALL use dbt-core with the Postgres adapter when the warehouse is Postgres and the Snowflake adapter when the warehouse is Snowflake, with a profile that the CLI supplies so the user never writes one by hand.

#### Scenario: Postgres project

- **WHEN** a project is rendered with `warehouse=postgres`
- **THEN** `vecten dbt debug` connects through the Postgres adapter with the provider's connection string

#### Scenario: Snowflake project

- **WHEN** a project is rendered with `warehouse=snowflake` and deployed to `prod`
- **THEN** `vecten dbt --env prod debug` connects through the Snowflake adapter

### Requirement: Layered layout

The dbt project SHALL be laid out as `staging/<source>_<entity>` models, one snapshot per staging model by default, then `core`, then `marts`, so data flows staging to snapshots to core to marts. A core entity MAY read several snapshots; every snapshot SHALL feed at least one core model. A restricted area declared in `vecten.toml` SHALL add `core_<area>` and `marts_<area>` beside `core` and `marts`, configured as model folders with `+schema` set to the area schema. A core model whose rows the default group must not read SHALL go to `core_<area>`, and the `model` skill SHALL say so.

#### Scenario: Layout after one modelled source

- **WHEN** a HubSpot `company` entity has been modelled
- **THEN** a `staging_hubspot_company` model, a `snapshot_hubspot_company` snapshot and a `company` core model exist
- **AND** the core model reads from the snapshot, not from raw

#### Scenario: Layout with an area

- **WHEN** `[areas.finance]` is declared and a finance mart is modelled from invoices only finance may read
- **THEN** the invoice entity is in `core_finance` and the mart is in `marts_finance`

### Requirement: Dialect-neutral project

The rendered dbt project SHALL build on both Postgres and Snowflake from the same model code. Snowflake-only constructs MUST NOT appear in rendered models or macros.

#### Scenario: Same models on both adapters

- **WHEN** the fixture project is built on Postgres and on Snowflake
- **THEN** both builds succeed with identical model names and schemas

### Requirement: dbt pass-through

`vecten dbt <args>` SHALL invoke dbt with the given arguments against the project's profile and target, forwarding dbt's output and exit code unchanged. It SHALL interpret one argument of its own, a leading `--env <env>` (or `--env=<env>`), and no other; an `--env` anywhere else SHALL be refused as a usage error, because dbt has no such option. Without `--env` it SHALL run against the laptop stack's warehouse, and on a Snowflake project, which the laptop stack cannot serve, it SHALL refuse and name both `vecten dbt --env <env>` and `vecten dbt-build-local`. It is the one command outside the CLI's `--json` and exit code contract.

#### Scenario: Forwarded command

- **WHEN** `vecten dbt run --select core` is run
- **THEN** dbt runs the `core` selection and `vecten` exits with dbt's exit code

#### Scenario: Snowflake project without an environment

- **WHEN** `vecten dbt debug` is run in a Snowflake project
- **THEN** it exits 3 without running dbt and names `vecten dbt --env <env>` and `vecten dbt-build-local`

#### Scenario: A misplaced environment flag

- **WHEN** `vecten dbt test --env prod` is run
- **THEN** it exits 2 without running dbt and says to put `--env` first

### Requirement: dbt dependencies are resolved by vecten-platform

`vecten-platform` SHALL resolve dbt dependencies before every build: the `vecten_convention` package, which carries the convention tests and macros, taken from the installed `vecten-platform` wheel and checked against the version in the versions table, a `local:` entry for every installed extension that declares `vecten.dbt_packages`, resolved from where the package is installed, and then the project's own packages from `dbt/project-packages.yml`. `vecten dbt deps`, `dbt-build-local` and the dbt DAG SHALL all go through it, so project, extension and convention models build identically on a laptop, in CI and on the VM. `dbt/packages.yml` SHALL be generated before every run with `local:` paths, which are machine-specific, so it and the `dbt/package-lock.yml` that `dbt deps` writes SHALL be git-ignored and left out of the bundle, while `dbt/project-packages.yml` SHALL be committed and shipped with the rest of `dbt/`.

#### Scenario: Extension dbt package

- **WHEN** an extension declaring `vecten.dbt_packages` is listed in `vecten.toml` and dependencies are resolved
- **THEN** `packages.yml` holds a `local:` entry pointing at the installed package's dbt directory
- **AND** the extension's models build with the project

#### Scenario: Convention package

- **WHEN** a fresh project resolves dependencies
- **THEN** `packages.yml` holds a `local:` entry for the `vecten_convention` package bundled in the installed wheel, whose version matches the versions table, and the convention tests run from it

#### Scenario: Project package on every machine

- **WHEN** `dbt/project-packages.yml` lists `dbt-labs/dbt_utils` at version `1.3.0` and dependencies are resolved by `vecten dbt deps`, `dbt-build-local` or the dbt DAG's `deps` task
- **THEN** `packages.yml` holds the generated `local:` entries followed by that entry, and `dbt deps` installs `dbt_utils` 1.3.0

### Requirement: Credential-free local build

`vecten dbt-build-local` SHALL build and test the whole project with no warehouse credentials: against a disposable Postgres container for Postgres projects, and against a Snowflake emulation on DuckDB for Snowflake projects. dbt SHALL build against an empty Ossie directory, because `osi/datasets.json` is the build's output and not its input, in a database named after `[warehouse] database` (`warehouse` when unset) so the generated sources match the build. After a green build it SHALL run the shared generator, rewrite `osi/datasets.json` from the manifest and catalog, and check the root `osi/` with `dbt parse`, failing and naming the document dbt cannot parse. The disposable environment SHALL be removed afterwards, and the result SHALL be written as a record under `.vecten/` for `next` to read. The emulation has one warehouse and no dynamic tables, so it SHALL build a `dynamic_table` model as a table of the same name and ignore a model's `snowflake_warehouse`; the build Airflow runs on Snowflake is unaffected.

#### Scenario: Postgres project on a laptop

- **WHEN** `dbt-build-local` is run in a Postgres project with Docker and no credentials
- **THEN** a temporary Postgres container is started, the project builds and tests, and the container is removed

#### Scenario: Snowflake project without an account

- **WHEN** `dbt-build-local` is run in a Snowflake project with no Snowflake credentials
- **THEN** the project builds and tests against the DuckDB-backed emulation

#### Scenario: Dynamic table on its own warehouse

- **WHEN** a Snowflake mart is materialized as `dynamic_table` with `target_lag` and `snowflake_warehouse` set, and `dbt-build-local` is run
- **THEN** the emulation builds and tests the mart as a table and the build passes
- **AND** `osi/datasets.json` names the mart as it is named on Snowflake

#### Scenario: Convention test failure

- **WHEN** `dbt-build-local` runs and a convention test fails
- **THEN** the command exits non-zero and the failing test and model are named in the output
- **AND** `osi/datasets.json` is not rewritten

#### Scenario: Renamed mart after its metric is edited

- **WHEN** a mart is renamed and the metric that used it is edited in `osi/metrics.json` first
- **THEN** `dbt-build-local` passes and `osi/datasets.json` names the new mart and not the old one

#### Scenario: Description change reaches the datasets file

- **WHEN** a mart column's description is changed in `schema.yml` and `dbt-build-local` passes
- **THEN** `osi/datasets.json` carries the new description on that field
- **AND** `osi/metrics.json` is unchanged

### Requirement: Generated datasets must be fresh in CI

CI SHALL build the project, regenerate `osi/datasets.json` and compare it with the committed file, failing the run when they differ, so the model the `mcp` component loads from git never lags the dbt project.

#### Scenario: Stale datasets committed

- **WHEN** a pull request changes a mart model and does not commit the regenerated `osi/datasets.json`
- **THEN** CI fails and names `osi/datasets.json` as stale

### Requirement: dbt runs under Airflow from the shipped bundle

The rendered project SHALL include an Airflow DAG that builds the dbt project from the shipped content bundle against the environment's warehouse, using the same profile mechanism as the CLI and resolving dbt dependencies through `vecten-platform` first. It SHALL be scheduled on the Airflow assets the sync DAGs emit: by default once every group's asset has updated, or, as the DAG file chooses, on the assets of the groups it names and once any one of them has updated. It SHALL archive `run_results.json` and `sources.json` to the bucket per run, after a green build of the whole project SHALL write the bundle's commit as the environment's built commit, and after any green build SHALL emit the `dbt_build` asset, whose event records the run's selection, for other DAGs to schedule on.

#### Scenario: Scheduled build

- **WHEN** the dbt DAG runs on the deployed stack
- **THEN** the dbt project builds against the environment's warehouse, the run's success or failure is visible in Airflow, its results are archived to the bucket, and on success the built commit advances to the bundle's commit

#### Scenario: Freshness

- **WHEN** the dbt DAG runs source freshness on `_loaded_at` and a source is stale
- **THEN** `sources.json` in the bucket records it and `vecten issues` lists it resolved by `connector`

#### Scenario: Build on any group

- **WHEN** the DAG file builds on the `hourly` and `daily` groups with `trigger="any"` and the `hourly` sync completes
- **THEN** the dbt DAG runs without waiting for the `daily` sync

#### Scenario: A misspelt group

- **WHEN** the DAG file names a group no connector declares
- **THEN** the DAG file fails to import with a message naming the group and the declared ones

#### Scenario: Built signal

- **WHEN** the build and the convention tests pass
- **THEN** the `dbt_build` asset is emitted, and a DAG scheduled on it runs
- **AND** when the build fails, no `dbt_build` asset is emitted

### Requirement: Rebuilds keep their grants on Snowflake

The rendered `dbt_project.yml` of a Snowflake project SHALL set `+copy_grants: true` for every model, so that a relation dbt replaces keeps the privileges of the relation it replaces, in the same statement. `vecten update` SHALL add the setting to an existing project. The credential-free local build SHALL build with the same setting, or SHALL turn it off for the emulation only when the emulation cannot accept it.

#### Scenario: Dataset grant across a rebuild

- **WHEN** the `sales` group holds a dataset grant on `marts.orders` and the dbt DAG rebuilds `orders` with `CREATE OR REPLACE`
- **THEN** the `sales` role can read the rebuilt `orders` before any reconciliation runs

#### Scenario: Setting turned off by a model

- **WHEN** a Snowflake model sets `copy_grants: false`
- **THEN** the convention test fails naming the model

### Requirement: dbt DAG run parameters

The dbt DAG SHALL offer the run parameters `select` and `exclude`, each a space-separated list of dbt node selectors, and `full_refresh`, a boolean, and SHALL pass them to `dbt build`. The DAG file SHALL set their defaults, which are an empty selection, no exclusion and no full refresh, so a scheduled run builds every node. A selector that starts with `-` SHALL be refused. A build whose `select` or `exclude` is not empty SHALL leave the built commit unchanged, since it does not build the whole project. The DAG file SHALL be able to override whether the DAG starts paused when it first appears, as the sync DAG options do.

#### Scenario: Intraday refresh

- **WHEN** the dbt DAG is triggered with `select` set to `tag:intraday`
- **THEN** dbt builds only the nodes tagged `intraday`, the convention tests run, the `dbt_build` asset is emitted with that selection, and the built commit does not change

#### Scenario: Full refresh

- **WHEN** the dbt DAG is triggered with `full_refresh` set to true
- **THEN** `dbt build` runs with `--full-refresh` over every node and the built commit advances on success

#### Scenario: A selector that is a flag

- **WHEN** the dbt DAG is triggered with `select` set to `--vars {}`
- **THEN** the build task fails without running dbt

### Requirement: Project dbt packages are pinned

`dbt/project-packages.yml` SHALL hold one key, `packages`, a list whose every entry is either a dbt hub package, `package: <owner>/<name>` with `version` set to one exact release `X.Y.Z`, or a public git repository, `git: https://...` with `revision` set to a full 40-character commit id and an optional `subdirectory`. Resolution SHALL fail with exit 6, naming the file and the entry, before dbt runs and without writing `packages.yml`, when an entry is unpinned (a range, a list of ranges, a partial version, a tag or a branch), names a `local`, `private` or `tarball` package, carries a key outside these, uses a URL that is not `https://` or that carries credentials, Jinja, a query or a fragment, lists a package twice, or installs under the name of a generated `local:` entry. The refusal SHALL NOT repeat a refused URL, which may hold a token. Private git packages are out of scope: the hosts hold no git credential.

#### Scenario: Unpinned version

- **WHEN** an entry is `package: dbt-labs/dbt_utils` with `version: ">=1.0.0"`
- **THEN** `vecten dbt deps` exits 6 naming `dbt/project-packages.yml`, the package and the version, and dbt does not run

#### Scenario: Git package on a tag

- **WHEN** an entry is `git: https://github.com/acme/helpers.git` with `revision: v1.2.0`
- **THEN** resolution fails with exit 6 asking for a 40-character commit id

#### Scenario: Collision with a generated entry

- **WHEN** an entry would install a package named `vecten_convention`, or named like an installed extension's dbt project
- **THEN** resolution fails with exit 6 naming the package and the generated `local:` entry that already installs it

### Requirement: dbt against a deployed environment

`vecten dbt --env <env> <args>` SHALL run dbt against the environment's own Snowflake warehouse as its `LOADER` service user, signing in with `SNOWFLAKE_LOADER_PRIVATE_KEY` read from that environment's secrets store with the human's cloud login, in the database and warehouse `snowflake_names` gives for the environment, with the profile's `local` target, as the dbt DAG does. The credential SHALL reach dbt through the process environment only, also under a `DBT_ENV_SECRET_` variable so dbt scrubs it from what it logs and prints, and SHALL NOT be written to `profiles.yml`, any other file, or vecten's output. On a Postgres project it SHALL refuse with exit 4 before any cloud call, because a deployed Postgres warehouse sits on the deployment's private network. A project without deploy answers SHALL be refused with exit 4.

#### Scenario: Debug against prod

- **WHEN** `vecten dbt --env prod debug` runs in a deployed Snowflake project
- **THEN** dbt connects as `LOADER` to the `prod` account's database and `<PROJECT>_PROD_WH`, and no file in the project holds the private key

#### Scenario: Any command on another environment

- **WHEN** `vecten dbt --env staging build --select marts` runs
- **THEN** dbt builds the selection in the `staging` environment's warehouse and `vecten` exits with dbt's code

#### Scenario: Postgres project

- **WHEN** `vecten dbt --env prod compile` runs in a Postgres project
- **THEN** it exits 4 naming the private network, reads no secret and runs no dbt

### Requirement: Prod runs build nothing

On the environment named `prod`, `vecten dbt --env prod` SHALL run only the dbt commands `clean`, `compile`, `debug`, `deps`, `docs generate`, `docs serve`, `list` (`ls`), `parse`, `show`, `source freshness` and `test`, read with dbt's own argument parser, and SHALL refuse every other command, and arguments that name no command, with exit 4 before it reads any secret. Options SHALL be read by dbt's parameter, so every spelling of an option counts. It SHALL refuse every command given `--target` (`-t`), `--profile`, `--profiles-dir` or `--project-dir`, since the check below parses the project, profile and target vecten sets; SHALL refuse `test` given `--store-failures` or `--exclude-resource-types` (`--exclude-resource-type`); SHALL run `test` with unit tests excluded through `DBT_EXCLUDE_RESOURCE_TYPES`, since each unit test creates a temporary table; and SHALL drop from both the check's and the run's environment every inherited variable that sets a dbt option, in both its `DBT_` and `DBT_ENGINE_` spellings. Before `test` or `source freshness`, which execute the project's on-run hooks, it SHALL parse the project with `dbt parse`, without the credential and with the run's `--vars`, and refuse with exit 4, naming them, when any package declares an `on-run-start` or `on-run-end` hook or, for `test`, when any test stores its failures through `store_failures` or `store_failures_as` set to `table` or `view`.

#### Scenario: Read-only command

- **WHEN** `vecten dbt --env prod test --select company` runs in a project without hooks or stored failures
- **THEN** dbt runs the selected data tests as `LOADER` with unit tests excluded, and `vecten` exits with dbt's code

#### Scenario: A command that builds

- **WHEN** `vecten dbt --env prod run`, `build`, `seed`, `snapshot`, `clone`, `retry`, `run-operation` or a command not on the list is run
- **THEN** it exits 4 naming the command and the commands prod allows, and reads no secret

#### Scenario: A hook that writes

- **WHEN** the project's `dbt_project.yml` declares an `on-run-end` grant and `vecten dbt --env prod test` runs
- **THEN** it exits 4 naming the hook, and dbt's test command does not run

#### Scenario: Stored failures

- **WHEN** a test is configured with `store_failures: true` and `vecten dbt --env prod test` runs
- **THEN** it exits 4 naming the test

#### Scenario: Another target, profile or project

- **WHEN** `vecten dbt --env prod test --target audit`, or the same with `-t`, `--profile`, `--profiles-dir` or `--project-dir`, is run
- **THEN** it exits 4 naming the options, before the check parses and before any secret is read

#### Scenario: dbt settings in the shell

- **WHEN** the shell sets `DBT_ENGINE_STORE_FAILURES`, `DBT_ENGINE_EXCLUDE_RESOURCE_TYPES` or `DBT_ENGINE_TARGET` and `vecten dbt --env prod test` runs
- **THEN** neither the check nor the run sees them, the run's target is the one the check parsed, and unit tests stay excluded

#### Scenario: Commands that never execute hooks

- **WHEN** the project declares hooks and `vecten dbt --env prod compile` runs
- **THEN** dbt compiles the project, because `compile`, `show` and `docs generate` never execute on-run hooks

### Requirement: Parse project datasets in the selected environment's database

When the Snowflake target database differs from the project's generated database,
`vecten dbt --env` SHALL give both its project preflight and dbt command a temporary
copy of the project's Ossie documents with matching three-part sources qualified for
that target. Other sources and all metrics SHALL be preserved.

#### Scenario: A shared-account environment parses a mart

- **WHEN** the committed source is SHOP.marts.customers and the environment uses SHOP_DEV
- **THEN** dbt parses SHOP_DEV.marts.customers and the committed document keeps its original bytes
