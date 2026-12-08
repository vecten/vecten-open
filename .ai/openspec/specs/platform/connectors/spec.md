# platform/connectors Specification

## Purpose
How dlt sources are wired into a project: the two paths into `connector add`, how a custom source starts from a generic scaffold, what `connector add` renders and declares, how a source is run locally and inspected, and the deliberate absence of Vecten-authored connectors.

## Requirements

### Requirement: Add a dlt verified source by name

`connector add <source>` SHALL wire the dlt verified source of that name into the project, or the connector of that name provided by an installed extension through `vecten.connectors`. An unknown name SHALL be refused with an error that says the name is neither a dlt verified source nor an installed extension connector and points to the generic paths and the `connector` skill.

#### Scenario: Known verified source

- **WHEN** `connector add hubspot` is run
- **THEN** the HubSpot verified source is wired under `connectors/hubspot/`
- **AND** `hubspot` is declared in `vecten.toml`

#### Scenario: Extension connector

- **WHEN** an extension declaring an `attio` connector through `vecten.connectors` is listed in `vecten.toml` and `connector add attio` is run
- **THEN** the extension's connector is wired under `connectors/attio/`
- **AND** `attio` is declared in `vecten.toml` with the extension's `type` and `version`

#### Scenario: Unknown source name

- **WHEN** `connector add nosuchsource` is run
- **THEN** the command exits non-zero and nothing is rendered

### Requirement: Add a generic dlt source with a scaffold

`connector add <name> --from rest`, `--from sql` and `--from filesystem` SHALL render a scaffold for dlt's `rest_api`, `sql_database` and `filesystem` generic sources respectively, under `connectors/<name>/`, ready for an agent or user to fill in. A custom source SHALL start from one of these scaffolds, so that it receives the same rendered artefacts and declaration as every other source.

#### Scenario: REST scaffold

- **WHEN** `connector add billing --from rest` is run
- **THEN** `connectors/billing/` contains a `rest_api` source scaffold with placeholders for base URL, resources, pagination and incrementality

#### Scenario: Unknown generic kind

- **WHEN** `--from kafka` is given
- **THEN** the command exits non-zero and lists `rest`, `sql` and `filesystem`

### Requirement: What connector add renders

For every added source, `connector add` SHALL render `connectors/<source>/`, one sync DAG per object group in `orchestration/dags/`, a dbt `sources.yml` entry for the source's raw schema, and a connector test that replays recorded fixtures without network access.

#### Scenario: Rendered artefacts

- **WHEN** `connector add hubspot` completes
- **THEN** `connectors/hubspot/`, at least one sync DAG and a `sources.yml` entry for `raw_hubspot` exist
- **AND** the connector test is skipped with a message naming `connector run --record` until fixtures exist

### Requirement: Fixtures are recorded, never shipped

`connector run <source> --record` SHALL save the source's responses as fixtures under `connectors/<source>/fixtures/`, and the rendered connector test SHALL replay them offline. The product MUST NOT ship pre-recorded fixtures for any source.

#### Scenario: First recording

- **WHEN** `connector run hubspot --record` completes successfully
- **THEN** fixtures exist under `connectors/hubspot/fixtures/`
- **AND** the connector test passes with network access disabled

### Requirement: Connector declaration

Every connector SHALL be declared in `vecten.toml` with its name, a `source` that is one of `dlt` (a verified source), `rest`, `sql`, `filesystem` and `custom`, and, once answered, an `access.groups` list naming the groups that may read its raw schema. `connector run`, `raw schema` and `next` SHALL behave the same for every source kind. There is no connector type reserved for a paid tier; a connector from an extension is declared like any other.

#### Scenario: Declaration after add

- **WHEN** `connector add hubspot` completes
- **THEN** `vecten.toml` declares `hubspot` with `source = "dlt"`

#### Scenario: Access recorded on the declaration

- **WHEN** the access question for `hubspot` is answered with `sales` through `vecten answer`
- **THEN** the `hubspot` declaration carries `access.groups = ["sales"]`

#### Scenario: Wanted source becomes declared

- **WHEN** `hubspot` is in the `wanted` list and `connector add hubspot` completes
- **THEN** `hubspot` is removed from `wanted` and declared as a connector

#### Scenario: Scaffold replaced by the skill

- **WHEN** the `connector` skill replaces the body of a generic scaffold with its own source
- **THEN** the declaration's `source` becomes `custom`

#### Scenario: Connector from an extension

- **WHEN** `connector add` finds the source in an installed extension
- **THEN** it is declared with the kind the extension states and nothing marks it as paid

### Requirement: Sync DAG behaviour

Each rendered sync DAG SHALL run one task per object, with an independent checkpoint per object and retries at object level, so a failure in one object does not block or reset the others. It SHALL emit an Airflow asset per object group for the dbt DAG to schedule on, only once every object of the run has synced; a run in which any object failed or did not run SHALL emit no asset and SHALL end failed. It SHALL post failures to the alert webhook when one is set. When the DAG file orders the objects in stages, each stage SHALL start once every object of the stage before it has synced, objects within a stage SHALL run in parallel, and the objects of a stage after a failed one SHALL not run.

#### Scenario: One object fails

- **WHEN** a sync DAG runs and one object's extraction fails
- **THEN** the other objects' tasks complete and keep their checkpoints
- **AND** the failed object is retried without re-extracting the succeeded ones

#### Scenario: No asset after a failed object

- **WHEN** a sync DAG runs and one object's extraction fails after its retries
- **THEN** the group's asset is not emitted, so the dbt DAG does not run on that sync
- **AND** the run ends failed, naming the failed object

#### Scenario: Ordered stages

- **WHEN** a sync DAG declares the stages `[["companies"], ["contacts"]]`
- **THEN** `contacts` starts only after `companies` has synced
- **AND** when `companies` fails, `contacts` does not run and the run's failure names it as not run

#### Scenario: A staged object's failure is keyed by the object

- **WHEN** an object in the second stage fails
- **THEN** its alert and its `vecten issues` entry carry the same id as for that object in a DAG without stages

### Requirement: A new sync DAG syncs at once

A sync DAG SHALL run its first sync as soon as it is unpaused, not at the next schedule boundary. It SHALL create the connector's raw schema and dlt's staging schema before its object tasks start, so objects loading in parallel never race on creating them.

#### Scenario: Fresh deploy syncs at once

- **WHEN** a new `@daily` sync DAG is unpaused at 10:00 UTC
- **THEN** a run for the latest whole day starts without waiting for midnight

#### Scenario: First sync of a connector

- **WHEN** a connector's raw schema does not exist and its DAG runs two objects in parallel
- **THEN** the schema exists before either object task starts, and neither fails on creating it

### Requirement: Destination follows vecten.toml

The dlt destination for every source SHALL be derived from the warehouse declared in `vecten.toml`, with credentials obtained through the provider interface, so that no connector file names a warehouse or a credential.

#### Scenario: Postgres project

- **WHEN** `vecten.toml` declares `warehouse = "postgres"`
- **THEN** `connector run` loads into the Postgres warehouse the provider resolves

#### Scenario: Snowflake project

- **WHEN** `vecten.toml` declares `warehouse = "snowflake"`
- **THEN** the same connector code loads into Snowflake with no change to `connectors/`

### Requirement: Raw tables land in the source schema

Every sync SHALL write its tables into the schema `raw_<source>` and nowhere else.

#### Scenario: First sync

- **WHEN** `connector run hubspot` completes for the `companies` object
- **THEN** a `companies` table exists in `raw_hubspot`

### Requirement: Run a sync locally outside Airflow

`connector run <source> [--object X]` SHALL run the source's sync from the shell without Airflow, for all objects or for the one named, and SHALL report rows loaded per object. It SHALL exit non-zero when any object fails, and SHALL write a run record under `.vecten/` with the outcome per object for `next` to read.

#### Scenario: Single object

- **WHEN** `connector run hubspot --object companies` is run
- **THEN** only `companies` is extracted and loaded and its row count is reported
- **AND** the run record under `.vecten/` names `companies` as succeeded

#### Scenario: Source not added

- **WHEN** `connector run stripe` is run and `connectors/stripe/` does not exist
- **THEN** the command exits non-zero and suggests `connector add stripe`

### Requirement: Dump raw table schemas

`raw schema <source> --json` SHALL output the tables in `raw_<source>` with their columns and types as JSON, for use by the `model` skill.

#### Scenario: Schema after a run

- **WHEN** `raw schema hubspot --json` is run after a successful sync
- **THEN** the output lists every table in `raw_hubspot` with column names and types

#### Scenario: No raw tables yet

- **WHEN** `raw schema hubspot --json` is run before any sync
- **THEN** the output is an empty table list and the exit code is 0

### Requirement: No Vecten-authored connectors

The product MUST NOT ship any connector authored by Vecten. The only sources available are dlt verified sources, dlt generic sources, and sources written in the project by its users or agents.

#### Scenario: Connector inventory

- **WHEN** the installed package and a rendered project are inspected
- **THEN** neither contains connector code of its own, and the rendered `connectors/` holds only its package marker
- **AND** `connector add` offers only dlt's verified and generic sources
- **AND** no connector of type `vecten-managed` is in the package, although the declaration type is accepted

### Requirement: Sync DAG options

`build_sync_dag` SHALL accept keyword options that the DAG file sets, each defaulting to the behaviour of a DAG without it: `stages` (the objects in order), `params` (run parameters), `pool` (an Airflow pool for the object tasks), `guard` (a function run before anything else), `timezone` (the IANA zone a cron schedule is read in) and `paused_at_creation` (whether the DAG starts paused, overriding the environment's default). Every declared run parameter SHALL be passed to the connector's `source()` as a keyword argument, with its default on a scheduled run and the value given on a manual one; a key the DAG does not declare SHALL NOT be passed. A guard that returns false SHALL skip the run with nothing synced, no asset emitted and no failure. An option the DAG cannot honour, such as an unknown timezone or stages naming an object twice, SHALL fail the DAG file's import with a message naming it.

#### Scenario: Defaults

- **WHEN** a DAG file calls `build_sync_dag` with none of the options
- **THEN** the DAG has no run parameters, no guard, the default pool, a UTC schedule and the environment's paused default

#### Scenario: Manual backfill

- **WHEN** a sync DAG declares a `since` parameter defaulting to null and a run is triggered with `since` set to `2026-01-01`
- **THEN** `source(since="2026-01-01")` is called for that run, and `source(since=None)` on the next scheduled run

#### Scenario: Halted source

- **WHEN** a sync DAG's guard returns false because a quota flag is set
- **THEN** the run succeeds with every other task skipped, no object is synced and no asset is emitted

#### Scenario: Local schedule

- **WHEN** a sync DAG is scheduled `0 6 * * *` with `timezone="Europe/Warsaw"`
- **THEN** its data intervals end at 06:00 in Warsaw, across daylight-saving changes

#### Scenario: Shared pool

- **WHEN** two sync DAGs name the same pool of one slot
- **THEN** their object tasks run one at a time across both DAGs, while discovery and the check run outside the pool

#### Scenario: Paused at creation

- **WHEN** a DAG file sets `paused_at_creation=True` and the DAG appears on an environment whose default is unpaused
- **THEN** the DAG starts paused, and the setting does not change a DAG that already exists

### Requirement: Airflow Variable lookups are opt-in

Vecten syncs SHALL disable dlt's Airflow Variable provider by default and SHALL honor an explicit
`PROVIDERS__ENABLE_AIRFLOW_SECRETS` setting.

#### Scenario: Start a sync with default configuration

- **WHEN** a Vecten sync starts without an explicit setting
- **THEN** dlt skips Airflow Variables when resolving configuration and secrets

#### Scenario: Use configuration stored in Airflow Variables

- **WHEN** the project sets `PROVIDERS__ENABLE_AIRFLOW_SECRETS=true`
- **THEN** dlt can consult the Airflow Variable provider

### Requirement: Explicitly terminal object failures

A connector SHALL be able to mark an object failure as terminal. The sync task SHALL fail on that attempt and run its configured failure callback. Other extraction failures SHALL keep their configured retries.

#### Scenario: A metered source exhausts its credits

- **WHEN** the source explicitly reports a terminal error while extracting an object
- **THEN** Airflow makes one attempt and records the failed object
- **AND** alerts and issues identify the terminal exception even when it wraps an HTTP error
- **AND** an ordinary temporary error remains eligible for retries

### Requirement: Offline fixture replay preserves the recorded table shape

After a successful nonempty recording, Vecten SHALL save the dlt column types, key hints,
write disposition and nesting depth needed to load the recorded rows into their raw tables.
The rendered connector test and `vecten dbt-build-local` SHALL use this information offline.

#### Scenario: A connector stores each original record in a JSON column

- **WHEN** a connector records an object with a JSON column containing a list
- **THEN** offline replay exposes the JSON column and its list to staging queries in the same table

#### Scenario: A fixture contains rows only

- **WHEN** an object has a JSON Lines fixture without schema information
- **THEN** replay appends the rows using dlt's default type and nesting inference

#### Scenario: A resource changes its table name while yielding rows

- **WHEN** an item carries a persistent table-name hint
- **THEN** recording and replay use that name for the item and subsequent unmarked items
- **AND** a per-item table variant routes only the marked item

### Requirement: Record a bounded sample or use synthetic fixtures

Recording SHALL stop each synchronous resource after the requested number of input rows
(default and maximum 200) and SHALL trim the last yielded page. Connector code MAY read the
per-object budget before requesting a page. A recording-only hook MAY transform rows before
they reach the fixture writer or sample load. A connector declaration or extension MAY
disable recording, which SHALL refuse before loading connector code.

#### Scenario: A metered resource has more pages

- **WHEN** a recording reaches its limit
- **THEN** the runner stops pulling, without requesting the next page

#### Scenario: A connector uses invented rows

- **WHEN** an author checks hand-written JSON Lines fixtures
- **THEN** the CLI validates object records and checks filenames against explicit object groups offline
- **AND** a project that disables recording receives instructions for synthetic fixtures

#### Scenario: A REST endpoint reads its parent to fetch children

- **WHEN** a recording selects a dependent resource with a row limit
- **THEN** the runner bounds the synchronous parent and child iterators separately
- **AND** recording a connector still attempts its other declared objects

### Requirement: Run connector transformations offline from recorded inputs

In addition to recording output rows for warehouse replay, a user MAY explicitly record
JSON input rows before connector processing with `connector run --record --record-inputs`.
A participating connector SHALL accept an injectable reader at its source boundary. An input
sample SHALL identify the object and carry the expected transformation result from that run.
A failed extraction, load or fixture write SHALL preserve the previous input and output fixtures. The CLI SHALL refuse
input recording for a connector that declares an output fixture redactor.

The rendered connector test and local dbt build SHALL run the current source against each
saved input sample with network access blocked. A removed object, a parsing exception, an
unused input reader or changed output SHALL fail verification. With only output fixtures,
both entry points SHALL continue replaying the stored rows without importing the connector.

#### Scenario: A source renames a field

- **WHEN** the connector turns userId into user_id, then records both fixtures
- **THEN** the input fixture contains userId and the warehouse fixture contains user_id
- **AND** changing the connector to read a missing field fails the offline replay

#### Scenario: Recording inputs is not requested

- **WHEN** the user records ordinary fixtures
- **THEN** Vecten does not persist the upstream payloads

Input sampling SHALL count records within list pages and preserve the page boundary when
trimming the final page. Each selected object supports a single upstream reader. If its
parent and child both request live inputs, recording SHALL identify this limitation and
preserve earlier fixtures. Generated CI SHALL make declared connector dependencies
available to both commands that replay input samples.

An input sample SHALL record the output row limit of the run that captured it. Replay SHALL
stop the transformed output at that limit, at the same place as the recording did, so the
recorded rows and the replayed rows match under `--limit` and when one input yields several
rows.

#### Scenario: A limited recording of paged or fanned-out inputs

- **WHEN** a connector reads 100-row pages, or yields ten rows per input, and records with `--record --record-inputs --limit 3`
- **THEN** the output fixture holds three rows and the input fixture records the limit
- **AND** offline replay transforms the saved inputs and verifies the same three rows

#### Scenario: All captured inputs are filtered out

- **WHEN** input recording succeeds with zero output rows and there is no prior output fixture
- **THEN** the input fixture verifies that transformation offline with zero expected rows
- **AND** an empty refresh of an existing output fixture preserves its rows and companion files

#### Scenario: A connector dependency is a registered extension

- **WHEN** generated CI resolves a dependency for input replay
- **THEN** direct, transitive and build dependencies on registered local packages resolve from the checkout
- **AND** a registered Git package or a private index requirement cannot fall back to a public index
- **AND** connectors with only output fixtures do not need connector dependency installation

### Requirement: Checkpoint one unit of a metered object

A local or scheduled object run SHALL support append resources and merges by primary key using the default, delete-insert, upsert or insert-only strategy that opt into distinct loads, each carrying a resource-scoped cursor in dlt state. The runner SHALL load each unit successfully before requesting another and SHALL report the sum of recovered and newly loaded rows. Recording and input replay SHALL remain bounded to the sampled unit.

#### Scenario: A later unit fails

- **WHEN** a resource completes one unit and the next raises an error
- **THEN** a retry using the destination and a fresh working directory reads the committed cursor and starts at the next unit

#### Scenario: A continued unit fails to report progress

- **WHEN** a continued unit omits its completion marker or requests a cursor already visited in the run
- **THEN** the runner SHALL report the error before requesting another unit

#### Scenario: A unit could remove earlier rows

- **WHEN** a checkpointed table uses a resource or column merge key or a destination scope
- **THEN** extraction SHALL fail before any of that unit's rows load
- **AND** the check SHALL run when the resource reads its cursor, so the resource fails before its first upstream request
