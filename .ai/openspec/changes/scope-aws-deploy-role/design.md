# A deploy role scoped to its environment

`vecten bootstrap --env <env>` gives the GitHub deploy role what one environment's Terraform apply and ship need, and nothing in another environment of the account. The session stays fully trusted inside its own environment: it runs commands as root on its hosts. The boundary this change draws is the one around sibling environments, unrelated workloads and account administration. [Inventory](inventory.md) · [Current limitation](../../../../SECURITY.md)

## Policies

Bootstrap writes the deploy role's policies from values it has already verified: the AWS account, the region, the project, the environment, its exact resource names, the hosted zone ID and the environment's domain. Each statement allows a service's actions, with the resource scoped wherever AWS takes a resource for them.

| Capability | Scope |
| --- | --- |
| Secrets | Read and write under `vecten/<project>/<env>/`; the trailing `*` covers the six-character ARN suffix. Creating a database with a managed master needs `CreateSecret` and `TagResource` on `rds!*` and `kms:DescribeKey`, made by RDS on the caller's behalf. |
| State | Objects `<env>/aws.tfstate`, `<env>/snowflake.tfstate`, `<env>/outputs.json` and their `.tflock`, in the state bucket bootstrap made; listing limited to those keys. |
| Artifacts | The one exact artifacts bucket: its configuration, and objects under `bundles/` for ship. |
| Databases | `db:`, `subgrp:` and `pg:` ARNs of `<prefix>-state` and `<prefix>-warehouse`, their subnet groups and their `-pg17` parameter groups. |
| Commands on hosts | `ssm:SendCommand` on `AWS-RunShellScript` and on instances tagged with this environment; `GetCommandInvocation` takes no resource and is pinned to the region. |
| DNS | `ChangeResourceRecordSets` on the zone, `ForAllValues:StringLike` on the record names `<domain>` and `*.<domain>`, type `A`, with a `Null` check so an empty request cannot pass. Reads of the zone, its tags, records and change status. |
| Compute and network | EC2 creation with both ownership tags required on the request; changes to existing resources only where both `vecten:project` and `vecten:env` match, on every side of an association; the Amazon Linux image read through its public SSM parameter. |
| Host roles | The existing conditioned IAM policy, unchanged: Terraform manages and passes only the environment's host roles and profiles, each carrying the environment's boundary. |

The role keeps region-wide EC2 reads, resource creation, and the calls AWS cannot scope by tag. The implementation lists each, with its reason, next to the policy it lives in, and a test fails when a wildcard resource has no entry.

The documents are written per service, not per action traced from the provider's source, so a provider upgrade that adds a read inside a service needs no change. A missing action shows as an `AccessDenied` naming it in the apply, and is added to the service's statement in the release that finds it.

## DNS by suffix

The previous design bound record writes to the exact record names, so every new hostname needed a `vecten bootstrap` run before deploy. Binding to the zone and the environment's domain means only a change of domain or zone does. Proved on 2026-12-08 with `terraform/aws/dns.tf`'s record resource and AWS provider 6.69.1:

| Case | Result |
| --- | --- |
| Three records at and under the domain | created |
| `airflow.other.<zone>` and `x<domain>` | `AccessDenied` |
| Two records removed and one added inside the domain, no policy change | applied |
| Destroy | applied |

Where one environment's domain is the parent of another's, the parent's deploy role can write the child's records. Bootstrap does not prevent that layout; the AWS guide says to avoid it.

### Changing the domain or the zone

Changing `domain` or `dns_zone` makes Terraform delete the old records and create the new ones in one apply, so for that apply the deploy role needs both places. Bootstrap therefore keeps the old one until its records are gone:

1. The operator changes the tfvars and runs `vecten bootstrap --env <env>`. Bootstrap reads the previous zone and domain from the DNS policy it wrote, and the records Terraform manages from the environment's state, which is what the apply will delete. While the state holds a record at the old place, the policy allows both places, and bootstrap says so and asks for another run after the deploy.
2. The deploy moves the records.
3. The operator runs bootstrap again. The state holds no old record, and bootstrap drops the old place.

A run that is repeated before the deploy changes nothing. If step 3 is skipped, the role can still write `A` records under the old domain, and every later bootstrap says so until it drops it. A second change of domain before the first is finished is refused, naming the records that remain.

An operator who changes the domain and deploys without step 1 gets `AccessDenied` on the new records. Running step 1 and deploying again completes the move.

## Master reads by tag

RDS tags each master secret it manages with `aws:rds:primaryDBInstanceArn`, a tag no caller can set or remove. The instance ARN is built from the identifier, which the module names exactly, so the boundary can name it before the instance exists, and neither a first deploy nor a restore waits for bootstrap. Proved on 2026-12-08:

| Case | Result |
| --- | --- |
| Master secret of the named instance, newly created | read allowed |
| Master secret of a sibling instance | `GetSecretValue` and `DescribeSecret` denied |
| An account administrator sets or removes the tag | refused (`InvalidParameterException`) |
| The instance renamed to `-old`, as the restore runbook does | the tag follows the rename, so the retired instance's secret falls out of the allowance |
| An instance restored from a snapshot under the original name, managed master enabled | its new secret carries the original ARN and is readable; the retired instance's secret is denied |

## The host boundary

The deploy role can update its hosts' inline policies, so a host's reach is whatever the boundary allows. In the same bootstrap run the boundary:

- allows master reads only on secrets whose `aws:rds:primaryDBInstanceArn` is one of the environment's two instance ARNs;
- drops CloudWatch Logs, which nothing on a host writes;
- pins every regional action to the environment's region.

Narrowing the boundary alone would change nothing today: a host's own policy already names exact ARNs, and the way to another environment's master runs through the deploy role.

## Reconciling a role

Each scoped policy has a deterministic name, `<prefix>-deploy-<service group>`, and is reconciled as bootstrap reconciles the boundary today: created when absent, given a new default version when its document changed, old versions pruned. On every run bootstrap attaches the scoped policies first and detaches `PowerUserAccess` last, so an interrupted run leaves the role with both and a rerun converges. Bootstrap reports the role's attachments at the end. It leaves alone any attachment it did not make and names it in the report.

`--keep-broad-deploy-role` keeps `PowerUserAccess` attached beside the scoped policies and says so in the report. A later run without the flag detaches it. Bootstrap never reattaches it on its own.

## Sharing an account

Before it changes anything, bootstrap lists the account's boundary policies. Each one's description names its project and environment, so bootstrap can say, for example, "this AWS account also holds staging of acme". It does not refuse: one account per environment stays the recommended layout, which `docs/deploy-aws.md` describes, and this change is the floor for installs that share one.

## One requirement for every cloud

`shared/deploy` states the bound once: an environment's deploy identity reaches only that environment's resources. This change adds it with AWS's scenarios. Google Cloud's change adds its own scenarios to the same requirement. On Google Cloud the bound is the project, so there is no broad role to keep and no flag. The capability table above is the shared inventory: a capability added on one cloud is added on the other in the same pull request.

## Verification

The aws-postgres release live check runs end to end under the scoped role. One denial probe reads a sibling environment's master secret from the deploy session and expects `AccessDenied`. A restore or a tier change runs when its own path changes, as the runbook already requires. Unit tests cover the documents: names, size against IAM's 6,144-character limit at the longest project and environment names, every wildcard resource listed with its reason, and the reconciliation order on fresh, repeated and interrupted runs.

## What stays open

- The role keeps region-wide EC2 reads, resource creation and the calls AWS cannot scope by tag.
- It can write any `A` record under its environment's domain, a child environment's domain included. After a change of domain this holds for the old one too, until bootstrap runs again.
- It stays fully trusted inside its environment: it runs commands as root on its hosts.
- Environments bootstrapped with `--keep-broad-deploy-role`, and those not yet bootstrapped again, keep `PowerUserAccess`.

## Relationship to #9

Issue #9 splits each host into a setup and a runtime identity. It adds host roles and changes no deploy-role capability: the conditioned IAM policy already covers any role carrying the environment's boundary. When it lands, its host roles take the boundary written here.
