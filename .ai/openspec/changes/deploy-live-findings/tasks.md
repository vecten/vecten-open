# Tasks

- [x] Run a Terraform command again when it lost Azure's empty-state lease race.
- [x] Refuse a Scaleway database lookup that finds several instances of one name, before any
  final snapshot; document finding and deleting the duplicates in the runbook.
- [x] Narrow the error-output filter to private keys, and report how many lines it withheld.
- [x] Unit tests for each, failing without the change.
