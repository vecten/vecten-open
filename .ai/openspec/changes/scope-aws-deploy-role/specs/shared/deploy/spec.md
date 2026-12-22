## ADDED Requirements

### Requirement: A deploy identity reaches only its own environment

The CI deploy identity of an environment SHALL reach only that environment's resources: its secrets scope, its state and artifacts storage, its database instances, commands on its own hosts, DNS records at and under its domain in its zone, and compute and network resources it owns. What a cloud cannot scope to one environment (region-wide reads, resource creation, calls that take no resource) SHALL be listed, each with its reason, beside the statement that grants it. `vecten bootstrap --env <env>` SHALL create the bound and converge on a rerun.

On AWS, bootstrap SHALL replace `PowerUserAccess` on the deploy role with scoped policies of deterministic names, attaching them before it detaches `PowerUserAccess`, and SHALL keep the conditioned IAM policy and the plan role as they are. `--keep-broad-deploy-role` SHALL keep `PowerUserAccess` attached and say so; bootstrap SHALL never attach it otherwise. Before it changes anything, bootstrap SHALL name every other environment of the same project in the account. When the domain or the zone changed, bootstrap SHALL keep the role's right to the previous one while the environment's Terraform state holds records there, SHALL say so, and SHALL drop it on the first run that finds none.

#### Scenario: Upgrading an AWS environment

- **WHEN** the operator runs `vecten bootstrap --env prod` on an environment whose deploy role holds `PowerUserAccess`
- **THEN** the role holds the scoped policies and no `PowerUserAccess`, and the next dispatched deploy applies and ships

#### Scenario: Interrupted upgrade

- **WHEN** bootstrap stops after attaching the scoped policies and before detaching `PowerUserAccess`, and the operator runs it again
- **THEN** the second run detaches `PowerUserAccess` and the role ends as after an uninterrupted run

#### Scenario: Broad role kept on request

- **WHEN** the operator runs `vecten bootstrap --env prod --keep-broad-deploy-role`
- **THEN** the role holds the scoped policies and `PowerUserAccess`, and bootstrap's report says the broad role was kept

#### Scenario: Sibling environment's master secret

- **WHEN** the scoped deploy session of `staging` reads the master secret of `prod`'s database in the same account
- **THEN** AWS refuses with `AccessDenied`, also when `prod`'s name begins with `staging`'s

#### Scenario: Record outside the domain

- **WHEN** the scoped deploy session writes an `A` record outside its environment's domain, or one whose name only ends in the domain's text
- **THEN** AWS refuses the change

#### Scenario: New hostname inside the domain

- **WHEN** a deploy adds a record under the environment's domain that no earlier deploy wrote
- **THEN** the apply creates it with no bootstrap run in between

#### Scenario: Domain changed

- **WHEN** the operator changes the environment's domain, runs `vecten bootstrap --env prod` and deploys
- **THEN** bootstrap's report says that the role reaches both domains and asks for another run after the deploy, and the apply deletes the old records and creates the new ones

#### Scenario: Old domain dropped

- **WHEN** the operator runs bootstrap again after that deploy
- **THEN** the role can no longer write a record under the old domain

#### Scenario: Domain changed again too early

- **WHEN** the operator changes the domain a second time while the environment's state still holds records under the first
- **THEN** bootstrap refuses, names the remaining records and changes nothing

#### Scenario: Another environment in the account

- **WHEN** the operator bootstraps `prod` in an account that already holds `staging` of the same project
- **THEN** bootstrap names `staging` before it changes anything, and goes on

### Requirement: An AWS host reads only its own environment's database masters

The permissions boundary every AWS host role carries SHALL allow reading an RDS-managed master secret only when its `aws:rds:primaryDBInstanceArn` tag names one of the environment's own database instances, SHALL allow no CloudWatch Logs action, and SHALL pin every regional action to the environment's region, so a host's inline policy, which CI can change, cannot reach another environment's databases.

#### Scenario: Broad inline policy

- **WHEN** CI gives a host an inline policy that allows every `rds!*` secret, and code on that host reads a sibling environment's master secret
- **THEN** the boundary refuses the read, and the host still reads its own environment's master

#### Scenario: Restored database

- **WHEN** the operator restores the state database under its original identifier and enables its managed master, as the runbook says
- **THEN** the host reads the new master with no bootstrap run, and the retired instance's master is refused
