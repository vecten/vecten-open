# Tasks

## Implementation

- [ ] **Scoped deploy policies.** In `deploy/aws/bootstrap.py`, write the policies of the [design's capability table](design.md#policies) under deterministic names, with each wildcard resource listed beside its statement with its reason. Unit tests: the documents for a fixed project and environment, every wildcard listed, the longest project and environment names under IAM's size limit, the DNS condition with its `Null` check.
- [ ] **Host boundary.** Master reads by `aws:rds:primaryDBInstanceArn` on the two instance ARNs, no CloudWatch Logs, the region pinned. Unit tests on the document; the existing Parameter Store refusal stays.
- [ ] **Reconciliation and the flag.** Scoped policies attached first, `PowerUserAccess` detached last, a rerun converges, attachments bootstrap did not make are reported and left; `--keep-broad-deploy-role` keeps the broad role and says so. Unit tests: fresh, repeated, interrupted between attach and detach, with and without the flag, an unknown attachment.
- [ ] **Shared account notice.** Bootstrap names every other environment of the project whose boundary policy is in the account, before it changes anything. Unit tests with none, one and a project whose name extends this one's.
- [ ] **Documentation.** `docs/deploy-aws.md` (the upgrade bootstrap, the flag, one account per environment recommended, nested domains to avoid), `SECURITY.md` (the limitation narrowed to environments still on the broad role), the generated runbook, the changelog.

## Verification

- [ ] **Release live check.** The aws-postgres combination of the 0.3.0 live checks runs end to end under the scoped role, after a bootstrap that detached `PowerUserAccess`, with one denial probe: the deploy session reads a sibling environment's master secret and gets `AccessDenied`. The results file records the role's attachments and the probe's error code.
