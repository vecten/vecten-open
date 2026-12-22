## Why

The GitHub Actions deploy role of an AWS environment holds AWS's `PowerUserAccess`. One project's environments usually share an AWS account, so a deploy job for `staging` can read `prod`'s secrets and run commands as root on its hosts. That crosses environments, which the setup and runtime identity split of [issue #9](https://github.com/vecten/vecten-open/issues/9) does not, so this change ships first, in 0.3.0. [Issue #11](https://github.com/vecten/vecten-open/issues/11) · [Revised plan](https://github.com/vecten/vecten-open/issues/11#issuecomment-7511613769)

## What Changes

- `vecten bootstrap --env <env>` replaces `PowerUserAccess` on the deploy role with scoped policies of its own. The policies allow each service the deploy job uses and scope it by resource where names are exact: the environment's secret prefix, its two buckets, its database identifiers, Run Command on its own hosts, and DNS records at and under its domain in its zone. EC2 changes are scoped by the ownership tags on existing resources.
- The host permissions boundary changes in the same run. Master secret reads are bound to the environment's database instances by the tag RDS sets on each master secret, CloudWatch Logs leaves it, and the region is pinned.
- Upgrading costs one `vecten bootstrap --env <env>` per AWS environment. A hostname change inside the environment's domain, a first deploy and a restore need no further bootstrap. A change of domain or zone needs one before the deploy and one after it.
- An explicit bootstrap flag, `--keep-broad-deploy-role`, keeps `PowerUserAccess`, so a missed action never blocks a production deploy.
- Bootstrap reports, by name, every other environment of the same project in the AWS account, so sharing an account is a visible choice. One account per environment stays the recommended layout and is not required.
- `shared/deploy` gains one requirement for every cloud: an environment's deploy identity reaches only that environment. Google Cloud's change refers to it instead of restating it.

## Impact

Read the [design](design.md) first, then the [inventory](inventory.md) of what a deploy job does, the [requirement](specs/shared/deploy/spec.md) and the [tasks](tasks.md). Code: `packages/vecten/src/vecten/deploy/aws/bootstrap.py` and its tests, `docs/deploy-aws.md`, `SECURITY.md`, the generated runbook and the changelog. The aws-postgres release live check runs under the scoped role, with one denial probe. Environments bootstrapped with the flag, and those not yet bootstrapped again, keep `PowerUserAccess` and the limitation `SECURITY.md` states.
