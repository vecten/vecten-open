# Restricted areas: outstanding live checks

These are the five checks still open after releases 0.1.1, 0.1.2 and 0.2.0.
The numbers refer to the [original tasks and recorded results](tasks.md). A restricted
area groups warehouse schemas so an administrator can grant them to named groups.
Use the [release runbook](../../../../../docs/releasing.md#the-releases-own-list) to
record results. The release tooling's Snowflake Standard account cannot create a
materialized view. The three checks that require one remain open until an Enterprise
sandbox is available. Replace `<env>` with the sandbox environment. Use its role names as described in
[Snowflake warehouse setup](../../../../../docs/mcp-identity.md#a-snowflake-warehouse-the-platform-builds).
The loader owns the objects dbt builds. The provisioner manages group access.

- [ ] 0.2 live (Snowflake Enterprise): create a materialized view and record how
  `SHOW TERSE OBJECTS` and `INFORMATION_SCHEMA.TABLES.TABLE_TYPE` identify it.
  AWS runs already covered ordinary tables, views, dynamic tables and Iceberg tables
  in 0.1.1rc2 and external tables in 0.1.2rc3.
- [ ] 3.11 deploy (Scaleway): declare the finance area under `[areas.finance]` in `vecten.toml`.
  Run `vecten ship --env <env>` on the test project. Grant the area to the test group,
  rebuild a model in `marts_finance`, then query it as a member of that group. AWS passed in
  0.1.1rc2 and 0.1.2rc3. The Scaleway run still needs an authenticated operator.
- [ ] 3.15 live (Snowflake Enterprise): create a materialized view owned by the loader
  in the test environment’s Snowflake database, under its `MARTS` schema. In that same
  database, as the provisioner, call
  `<database>.VECTEN_ACCESS.READ_GRANTS(NULL)`. Confirm it lists the view with the
  object type used by `DROP MATERIALIZED VIEW`. The AWS 0.1.1rc2 run verified the other
  object types in the original task across the shared and restricted schemas.
- [ ] 4.4 live (Snowflake Enterprise): verify a schema grant lets a group read a
  materialized view. Use a second group with no other access to the view for the dataset test.
  Use the dataset name whose source in the shipped `osi/datasets.json` is the view. If it
  has no entry, include it in the test project’s [semantic model](../../../../../docs/semantic-model.md)
  and ship the model first. Run `vecten grant <dataset> --group <group> --env <env>`,
  verify a member can query the view, then revoke the same dataset grant.
  Confirm the member loses access and `SHOW GRANTS TO ROLE <group_role>` no longer lists
  SELECT on the view. The dynamic-table case passed on AWS in 0.1.1rc2.
- [ ] 5.8 live (Snowflake): after group, user and model setup finishes, capture the
  provisioner role's grants with `SHOW GRANTS TO ROLE <provisioner_role>`. Follow
  [Group roles and bound roles](../../../../../docs/mcp-identity.md#group-roles-and-bound-roles)
  to bind an existing warehouse reader role to the test group and confirm it. Immediately
  repeat the same listing and compare the sets of grants. They must be
  identical. The AWS 0.1.2rc3 run showed that a group member could read through the
  bound role and the warehouse server restarted healthy. Setup and a build between the two captures
  prevented that run from establishing the isolated comparison.
