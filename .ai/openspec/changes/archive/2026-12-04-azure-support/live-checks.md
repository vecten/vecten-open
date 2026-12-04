# Azure release checks

The [release ledger](../../../../../scripts/live/ledger.toml) tracks each cloud and warehouse
combination separately. Its initial `v0.1.0` entries for Azure are placeholders. The
[0.2.0rc1 laptop checks](tasks.md#outstanding-live-verification) exercised local builds.
The following checks need deployed environments.

- [ ] (live, azure-postgres) Run [One combination, start to finish](../../../../../docs/releasing.md#one-combination-start-to-finish) with PostgreSQL on Azure. Complete the restore rehearsal below before final teardown.
- [ ] (live, azure-snowflake) Run [One combination, start to finish](../../../../../docs/releasing.md#one-combination-start-to-finish) with Snowflake as the warehouse for the Azure deployment.
- [ ] (live, azure-postgres) Follow the [Azure restore rehearsal](../../../../../docs/releasing.md#azure-restore-rehearsal). Restore the final dumps, compare owners and role memberships, and repeat the warehouse query after redeployment.

Record the candidate, cloud and observed result for each check. Update the ledger when the
[release completion criteria](../../../../../docs/releasing.md#finish) are met.
