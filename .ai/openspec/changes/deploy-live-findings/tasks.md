# Tasks

- [x] Run a Terraform command again when it lost Azure's empty-state lease race.
- [x] Refuse a Scaleway database lookup that finds several instances of one name, before any
  final snapshot; document finding and deleting the duplicates in the runbook.
- [x] Narrow the error-output filter to private keys, and report how many lines it withheld.
- [x] Unit tests for each, failing without the change.
- [x] Run a Terraform command again when Azure's state blob is leased but its lock ID is not
  written yet (0.2.1rc2 live checks).
- [x] Retry the setup host's read of a database master secret it was just granted, for up to
  two minutes, in both copies of the VM agent.
- [x] Name a refused warehouse certificate in the MCP's startup error, without the host.
- [x] Let the live checks' public check pass `deploy/warehouse-ca.pem` when every version a push
  could publish holds only certificates.
