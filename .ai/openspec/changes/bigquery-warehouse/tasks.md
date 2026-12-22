# Tasks

Each group is one pull request into `release/0.3.0`. Groups 1 to 7 add a changelog line.

## Before building

- [x] Build the scaffold on BigQuery with Python 3.14 and test grants after a rebuild. [It builds, and a table's access survives](spikes/BQ3.md).
- [x] Dry-run the compiled metric goldens against the fixture schema in the BigQuery sandbox, as they stand and with the three proposed compiler changes. All proposed statements pass, except `%` on `FLOAT64`. The [local compilation](spikes/BQ8.md) found 7 of 14 goldens wrong on BigQuery.
- [x] Decide on an emulator test. The [emulator trial](spikes/BQ7.md) failed on arm64 and amd64 alike, so there is none; local builds use real datasets.
- [x] Prove workforce identity federation end to end. [It works](spikes/BQ1.md), so people reach BigQuery through a workforce pool.
- [x] Try a workload identity pool in the project for people. [It works the same way](spikes/BQ2.md) and needs no organization role.
- [x] Load with dlt without a staging bucket and find the loader's roles. [Job User, and WRITER on two datasets per source](spikes/BQ4.md).
- [x] Record how the byte limit, cancellation and typed parameters behave. [The byte limit arrives as an HTTP 500](spikes/BQ5.md).
- [x] Find a custom role that manages access without reading rows. [Six permissions do it](spikes/BQ6.md), but the role can grant itself access.
- [x] Prove that the role that manages access works when it is granted on single datasets. [It does](spikes/BQ6.md), and other datasets stay out of its reach.
- [x] Decide which raw datasets the MCP may manage access on. [Those whose connector names a group](spikes/BQ6.md#raw-schema-grants) in `access.groups`.
- [x] Find out who can read a view. [The reader needs the tables behind it](spikes/BQ9.md), so `core` and `marts` stay tables.
- [x] Make the warehouse kind exhaustive in code ([#307](https://github.com/vecten/vecten-open/pull/307)).
- [x] Write the proposal, the design and the spec deltas.

## 1. Configuration and credentials

- [ ] The kind, the locator, the three tfvars and the connection specification; BigQuery stays refused outside tests until group 7.
- [ ] Google's default credentials, or the component's stored credential.
- [ ] Tests: a missing location and a shared data project are refused; every place that branches on the kind has a BigQuery case or says that it is not available.

## 2. Loading and modelling

- [ ] The dlt destination, with `raw_<source>_staging` for merges and no right to create datasets.
- [ ] The dbt profile, the two macro changes, the test that refuses views in `core` and `marts`, and local builds in `dev_<user>_` datasets.
- [ ] Prove a build inside the Airflow image, with the loader's rights only.

## 3. Compiler and statement policy

- [ ] Identifiers, time grains, NULL order and typed parameters, with a BigQuery golden file for every case.
- [ ] Time bounds converted to the column's type; NULL values refused; model errors for constructs BigQuery lacks; two-part sources read in the data project.

## 4. The MCP on BigQuery

- [ ] Signing, exchange and the token cache; a changed or disabled person's token dropped before the admin is answered.
- [ ] Grants by dataset entry and table binding, written with the version read; drift limited to the environment's pool; undeclared raw datasets refused.
- [ ] Dry run, byte limit, timeout with cancel, labels, and errors mapped by reason.
- [ ] The startup check of the server's own rights, under `standard` and `minimal`.
- [ ] Record how long the dry run takes, and change the design if it slows answers noticeably.

## 5. Setup

- [ ] The two-part script, safe to run again, restoring what was deleted; the commands for deleting and restoring a person's subject.
- [ ] Prove that Google fetches the server's published keys, also after a rotation.

## 6. Terraform and deploy

- [ ] `terraform/bigquery`, the thin root and its place in the order of roots; every cloud root accepts the kind and creates no warehouse instance.
- [ ] `bootstrap` on Google Cloud: the API, the MCP's role and the bindings, only when the warehouse is BigQuery.
- [ ] Tests: other entries of an access list survive an apply; taking the role from a raw dataset is refused while a group has access; a removed connector keeps its data; `destroy` keeps the datasets and never touches an existing warehouse.

## 7. Scaffold, commands and documentation

- [ ] `bigquery` in `init`, `answer`, `next`, `estimate` and the templates; the render matrix gains the Google Cloud forms and one on AWS.
- [ ] The guides and skills, with the organization requirement, the access window, the byte limit and [what stays open](design.md#what-stays-open).

## 8. Tests against BigQuery

- [ ] A fixture whose metric totals are checked by hand, run on Postgres in CI and on BigQuery on request.
- [ ] A `bigquery_live` tier without a deployment: sign-in, grant, refusal, revocation, the byte limit, the label, a load and a build, every golden statement as a dry run, and the same question over datasets Vecten did not create.

## Release check

- [ ] The `gcp-bigquery` live check of 0.3.0: deploy, load, model, and one question by two people, answered for one and refused for the other. The grant is revoked and the question refused. `destroy` keeps the datasets.
- [ ] Archive after the [Google Cloud change](../gcp-support/tasks.md) or before it, merging by hand the requirements both change.
