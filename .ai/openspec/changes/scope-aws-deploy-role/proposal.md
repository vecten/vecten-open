## Status

The plan was revised on 2026-12-08, before any implementation: [revised plan on issue #11](https://github.com/vecten/vecten-open/issues/11#issuecomment-7511613769). It binds DNS writes to the environment's domain suffix and master reads to the instance tag, both proven in a sandbox, scopes by service and resource in place of a per-action allow-list, and proves the role in the regular release live check. The inventory stands. Where that plan and the design, specs and tasks here differ, the plan holds until this change is rewritten to match it. No implementation starts from the tasks as written.

## Why

The GitHub Actions deploy role for one Vecten environment currently has AWS's `PowerUserAccess`. Its non-IAM access extends to other workloads in the account. An environment should be able to apply its Terraform and ship a release with a policy whose resources and remaining account-wide actions an operator can review. [Issue #11](https://github.com/vecten/vecten-open/issues/11) · [Current AWS guidance](../../../../docs/deploy-aws.md)

## What Changes

This design proposes replacing that managed-policy attachment at operator bootstrap. It also narrows the operator-owned permissions boundary on host roles, which limits the privileges Terraform can grant those roles. It preserves the GitHub trust, conditioned IAM rules for editing host roles, and separate plan role. A fresh install and a rerun on an existing role must converge on the same scoped permissions. The current dedicated-account guidance applies while the implementation and live verification are pending.

## Impact

Start with the [inventory by caller and AWS service](inventory.md), then review the [policy and migration decisions](design.md), [proposed deploy requirement](specs/shared/deploy/spec.md) and [implementation and release checks](tasks.md). This PR contains the design only. Issue #9 owns the separate change to how a VM obtains database setup and runtime credentials. [#9 design PR](https://github.com/vecten/vecten-open/pull/149)
