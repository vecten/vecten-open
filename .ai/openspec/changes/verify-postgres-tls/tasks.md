- [x] Include the database CA in each host release built from existing Terraform outputs.
- [x] Set verification parameters for each database client and the AWS admin tunnel.
- [x] Test upgrade compatibility, rollback to a legacy bundle, and certificate rejection.
- [x] Verify client reconnection, wrong CA, and wrong tunnel hostname on private AWS RDS.

- [ ] Upgrade a live Scaleway deployment from 0.2.0, verify reconnection, and confirm the clients refuse an unrelated CA.
- [ ] Upgrade a live Azure deployment from 0.2.0, verify reconnection, and confirm the clients refuse an unrelated CA.
- [ ] Run the live Azure final backup and restore rehearsal with both the database and roles dumps.
- [ ] Ship a live self-managed PostgreSQL warehouse project with its private CA in `deploy/warehouse-ca.pem` and confirm the deployed MCP can query the warehouse.
