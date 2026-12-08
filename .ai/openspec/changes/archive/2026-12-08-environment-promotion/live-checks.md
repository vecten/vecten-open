# Environment promotion: outstanding live check

One check is still open after releases 0.1.1 to 0.2.1. The number refers to the
[original tasks and recorded results](tasks.md). Use the
[release runbook](../../../../../docs/releasing.md#the-releases-own-list) to record results.
Required reviewers on a private repository need GitHub Enterprise, and the release tooling's
sandbox repositories are private, so the check stays open until a public sandbox repository or
an Enterprise organization is available.

- [ ] 8.4 deploy: with required reviewers on `prod`, the dispatched promotion waits for
  approval and then ships.
