# Tasks

Each group is one pull request into `release/0.3.0`. Groups 1 to 8 add a changelog line.

## Before building

- [x] Choose the private route to Postgres. [Private services access](spikes/G1.md), because Private Service Connect excludes the opt-in public address.
- [x] Verify Cloud SQL's certificate in full. [It works with the exact name, trailing dot included](spikes/G2.md).
- [x] Bound the deploy account with a role condition. [The condition can be bypassed](spikes/G3.md), so bootstrap creates the host accounts.
- [x] Restore a database from a backup that outlived it. [It works under the same name](spikes/G4.md).
- [x] Keep each host in its own folder of one bucket. [Conditions on object names hold](spikes/G5.md).
- [x] Find the plan account's roles. [A read-only set and the lock object](spikes/G6.md) are enough.
- [x] Check the host image, the metadata guard and Airflow's remote logs. [They work, with a wider guard](spikes/G7.md).
- [x] Run containers as another account than the host. [A token service does it](spikes/G8.md).
- [x] Check that Google sign-in lasts through a 75-minute GitHub Actions job. [It does](spikes/G9.md), with one sign-in step.
- [x] Compare a new project's quotas with two environments. [They fit](spikes/G10.md).
- [x] Retire a project and bootstrap it again. [It works by restoring the pool](spikes/G11.md).
- [x] Look for a way around the deploy account's limits, and limit its DNS writes to one domain. [A custom DNS role is needed](spikes/G12.md).
- [x] Write the proposal, the design and the spec deltas.

## 1. Object store and runtime provider

- [x] `open_store("gs://…")` with the methods of the other stores; a missing bucket raises, a missing object reads as missing. [Google's answers](spikes/G13.md) tell them apart.
- [x] `GcpRuntimeProvider` over Secret Manager; it skips secrets the prefix does not own and reports a Google error by type and status only.
- [x] `google-auth` and `google-cloud-storage` in `vecten-shared`, resolving with the Airflow image's set; importing the CLI loads no `google.*` module.

## 2. Terraform root

- [x] `terraform/gcp` with the other roots' variables and outputs, in `MODULE_ROOTS`, and the provider pinned in `versions.toml`.
- [x] Tests: no rule admits port 22; the Enterprise edition, deletion protection and retained backups are set; the connection is abandoned on delete; no password in the plan; each binding names only its host's prefix; `warehouse = "snowflake"` plans without a warehouse instance.

## 3. Bootstrap

- [x] Names, the REST client and `bootstrap`: labels, APIs, state bucket, pool, provider, accounts, bindings and the DNS role.
- [x] One table lists the deploy account's roles by the capabilities of the [AWS inventory](../scope-aws-deploy-role/inventory.md). A test fails when either side has a row the other lacks, and when a role can set a policy on the project or on an account.
- [x] Tests: a second run changes nothing; a project of another environment is refused before any write; a deleted pool is restored and its condition rewritten before sign-in; entries of deleted accounts are removed; a missing zone or project exits 3; a removed host loses its bindings, then its accounts; a changed domain keeps the old one until the state is clear of it.

## 4. Provision, admin access, snapshots and destroy

- [x] The control plane over Terraform's outputs, the administrator's password set from its secret, and admin access with `verify-full` on the current public address.
- [x] Final backups that `destroy` waits for; deletion protection lifted only after they succeed.
- [x] Decide and test how a backup is restored after a destroy, and record it in the design.
- [ ] Prove the DNS role on a zone in another project.

## 5. VM agent

- [x] `GcpBackend`, the metadata rule for every bridge with DNS open, and a third byte-identical copy of the agent; the rule in `AGENTS.md` names it.
- [x] Test on a VM that the rules are in place before the first container after a reboot.

## 6. Ship

- [ ] Scaleway's pointer and status protocol in a shared module; Scaleway's tests stay as they are.
- [ ] Google Cloud's ship on it; a status counts only for the request it answers.

## 7. Runtime identity

- [ ] The token service, its port rule and `GCE_METADATA_HOST` in the stack.
- [ ] The Google Cloud log settings in the stack, and an entry for each database's name in the hosts file of every container that connects to one.
- [ ] Tests: no answer without the header; the host account's token is never returned; only the Airflow and MCP bridges reach the port; a client that outlives its first token gets a second.

## 8. Scaffold, commands and documentation

- [ ] `gcp` in `init`, `answer`, `next`, `estimate`, the templates and the four workflows; the render matrix gains the Postgres forms and one Snowflake form.
- [ ] `docs/deploy-gcp.md`, the runbook with restore, retirement and the organization policies to check, `SECURITY.md` with what stays open, and the cloud lists elsewhere.

## Release check

- [ ] The `gcp-postgres` live check of 0.3.0: bootstrap, deploy, ship, a DAG with its log, the MCP answering a question, admin access on and off, and destroy.
- [ ] A restore rehearsal from the backups `destroy` kept, with the data and the MCP's answer unchanged.
- [ ] Denial probes as the deploy account: granting Owner, reading another project, writing a record beside the domain, and setting the zone's policy.
- [ ] An apply that holds the state lock for more than an hour.
