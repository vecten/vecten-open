# Azure release checks

The [release ledger](../../../../../scripts/live/ledger.toml) tracks each cloud and warehouse
combination separately. The
[0.2.0rc1 laptop checks](tasks.md#outstanding-live-verification) exercised local builds.
The following checks need deployed environments.

- [x] (live, azure-postgres) Run [One combination, start to finish](../../../../../docs/releasing.md#one-combination-start-to-finish) with PostgreSQL on Azure. Complete the restore rehearsal below before final teardown.
  - Live, 0.2.1rc1 on Azure: deployed on 0.2.0, ran `dbt_build`, upgraded to the candidate, deployed and ran `dbt_build` again, and shipped a pushed change. The maintainer skipped the query through an AI chat interface.
- [x] (live, azure-snowflake) Run [One combination, start to finish](../../../../../docs/releasing.md#one-combination-start-to-finish) with Snowflake as the warehouse for the Azure deployment.
  - Live, 0.2.1rc1 on Azure: deployed on 0.2.0 into the shared Snowflake account. The administrator ran the provisioner script and the first host shipped. `dbt_build` succeeded on 0.2.0 and again after the upgrade to the candidate. The maintainer skipped the query through an AI chat interface.
- [x] (live, azure-postgres) Follow the [Azure restore rehearsal](../../../../../docs/releasing.md#azure-restore-rehearsal). Restore the final dumps and compare owners and role memberships.
  - Live, 0.2.1rc1 on Azure: the generated runbook's restore path, followed line by line, restored the three database dumps and the roles dump. Owners and role memberships matched the pre-destroy listing exactly. The MCP was healthy and `dbt_build` succeeded on the restored data.
- [ ] (live, azure-postgres) In the same rehearsal, after the restore, the same signed-in user asks the same question through the MCP and gets the same answer as before the destroy.
  - Not run for 0.2.1rc1: the maintainer skipped the sign-in, so the pre-destroy listing held no person's role and no question was asked.
  - Not owed for 0.2.1: nothing since rc1 changes how the dumps are taken or restored, so the 0.2.1rc1 rehearsal stands. It runs at the next rehearsal a release owes.

Record the candidate, cloud and observed result for each check. Update the ledger when the
[release completion criteria](../../../../../docs/releasing.md#finish) are met.
