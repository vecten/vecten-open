# Google Cloud as a fourth cloud

A team with Owner on one Google Cloud project should get from `init` to a running environment with the same commands as on the other clouds. This page says how, and why each part differs where it does. [Proposal](proposal.md) · [Tasks](tasks.md)

## Not part of this change

- GKE, Cloud Run, AlloyDB, Spanner and Cloud SQL editions other than Enterprise.
- Creating projects, folders or billing links.
- SSH to hosts, by any route.
- Moving an environment between clouds.
- A release check of Snowflake on a Google Cloud host.

## Choices

| Question | Choice | Why |
| --- | --- | --- |
| Environment boundary | One project per environment | A project is Google's unit of access, quota and billing. Conditions inside a shared project do not cover creating or listing resources |
| Ship | The host pulls, as on Scaleway | Google Cloud has no run-command API that returns output, and SSH would need port 22 |
| Postgres network | Private services access | [Private Service Connect refuses the opt-in public address](spikes/G1.md) |
| Admin access | Opt-in public address with a list of ranges | The same path as Scaleway and Azure |
| Final snapshot | An on-demand backup that outlives the instance | [It keeps roles and grants and has no expiry](spikes/G4.md) |
| Host rights | Bootstrap creates the accounts and their project bindings | [A deploy account that manages accounts can bypass its limit](spikes/G3.md) |
| DNS rights | A custom role on the zone, limited to the domain | [DNS Admin can remove its own limit](spikes/G12.md) |
| Container identity | A runtime account, through a token service on the host | [It works with Google's libraries and Airflow unchanged](spikes/G8.md) |
| Bucket layout | One bucket, with a condition per host | [Conditions on names and listings hold](spikes/G5.md) |

## Accounts and roles

Bootstrap runs under the operator's login and creates everything that carries a right on the project. Terraform, under the deploy account, creates resources and the bindings on the environment's own bucket and secrets.

| Account | Used by | Rights |
| --- | --- | --- |
| `vecten-deploy` | The apply and ship workflows | Compute, Cloud SQL, Secret Manager, Storage and Service Networking Admin on the project; Service Account User on the host accounts; the custom DNS role on the zone |
| `vecten-plan` | Pull requests and pushes to main | [Viewer roles, reading the state, writing the lock object](spikes/G6.md) |
| Host account, one per host | The root-owned agent | Reading its bundles; writing its ship status; the `setup` scope on the setup host; minting tokens for its runtime account |
| Runtime account, one per host | The containers | Its components' secret scopes and bucket folders; on the MCP host, three build records |

The setup host stores the credentials it generates in secrets that Terraform creates empty. It gets the right to add and read versions on exactly those.

Under `minimal` the one runtime account serves both components, as the one VM identity does on the other clouds.

The capability list is the one [the AWS change](../scope-aws-deploy-role/design.md#policies) uses, and so is its requirement that a deploy identity reaches only its own environment. A capability added on one cloud is added on the other in the same pull request.

### What stays open

- Inside its project the deploy account is trusted: it can share a bucket or a secret, and it can run code on the hosts.
- The plan account can delete a lock another run holds.
- Adding a host, or changing a host's rights, needs `vecten bootstrap` before `vecten deploy`.
- Where one environment's domain is the parent of another's, the parent's deploy account can write the child's records, as on AWS.

## Tokens for containers

The metadata server gives the host account's token to anything that can reach it, so the agent blocks it for every container bridge. DNS must stay open, because the same address is the resolver. [Blocking only port 80 is not enough](spikes/G7.md).

A root-owned service then gives containers the runtime account's token in the metadata server's own protocol. [Listening on one bridge's address does not keep other bridges out](spikes/G8.md), so a firewall rule does. The rules do not see a container on the host's network, so none may use it.

The rule goes in before the VM's first container, not with its first release: the certificate renewal runs a container on a host nothing was shipped to. So user data carries the agent and installs its guard, which reads the cloud from the watcher's settings until a release exists. At a reboot the guard runs before Docker, and Docker stays down if it fails. The setup SQL runs on a bridge, not on the host's network as on the other clouds.

On 28 December 2026 a throwaway VM ran the module's user data, with two containers that kept asking for a token across a reboot. The guard was done 6.6 seconds before Docker was up, neither container got a token, and names always resolved. A container on the host's network did get one.

The agent works as the runtime account wherever the host account holds no right: it reads the component's secrets with a token it mints. The host account reads the bundles and the `setup` scope and writes the generated credentials and the ship status. The status has a folder of its own, because DAG code can write the component's folder, and CI rolls a host back to the release its status names.

Which components a host runs can change after its first boot, and its runtime account's rights change with them. User data runs once, so Terraform also keeps the watcher's settings in a metadata entry, `vecten-watch`, which the watcher reads on every run. A run that cannot read it stops before the pointer and the timer repeats it, because a ship on outdated settings would read secrets as the wrong account.

The VM agent stays on the standard library of Python 3.9. Its copy in `terraform/gcp` is byte-identical, as Scaleway's is.

## Postgres

- PostgreSQL 17, Enterprise edition set explicitly. Backups are kept seven days, with point-in-time recovery.
- The private connection uses `deletion_policy = "ABANDON"`. Without it, [the network cannot be deleted straight after the instances](spikes/G1.md).
- The shared CA (`GOOGLE_MANAGED_CAS_CA`) covers the private and the public address. [Its name ends in a dot, which clients must keep](spikes/G2.md). The name does not resolve by itself: libpq clients take the address as `hostaddr`, and asyncpg needs a DNS record or a hosts entry.
- `cloudsqlsuperuser` is the administrator's role. It is not a superuser.
- The public address is new each time it is turned on.

### Restoring after a destroy

A final backup is restored into the empty instance that `deploy` creates, never into one the restore makes. The network and the settings then stay Terraform's, and nothing has to be imported.

1. `deploy` the environment again.
2. For each instance, call `instances/<name>/restoreBackup` with `backup` set to the name `destroy` printed, `projects/<project>/backups/<id>`.
3. `deploy` again. The old administrator's password comes back with the backup, and this sets the current one.
4. `ship`, whose setup sets the other database passwords.

Steps 1 to 3 were tried on 28 December 2026 with a throwaway script, on the smallest PostgreSQL 17 instance with a public address. The script created the instances through the API, not through Terraform, and called the same code as `destroy` and `deploy` for the backup and the password.

| Step | Result |
| --- | --- |
| Final backup | 62 s, still there after the instance was deleted |
| Create an empty instance under the old name | 202 s |
| Restore into it | 343 s |
| Settings, address and certificate name | Same as before the restore |
| Rows, roles, memberships, grants and databases | Back |
| Administrator's password | The old one works and the new one is refused, until it is set again |

## Ship

The pointer and status protocol moves from Scaleway's code into a module both clouds use. Scaleway keeps its key handover on top; Google Cloud needs none, because the host account reads the bucket.

## Bootstrap and retirement

[Google keeps deleted names](spikes/G11.md), so bootstrap restores a pool, provider or custom role it finds deleted. A restored provider still trusts its old repository until bootstrap changes it. Bindings go before accounts when a project is retired, because an account made again under the same name once received the old one's access.

## Code

- The CLI and the runtime packages sign requests with `google-auth` and call Google's REST APIs, plus `google-cloud-storage` for objects. The client libraries for each service bring gRPC and are large. Every `google.*` import happens inside the call that needs it.
- `terraform/gcp` has the file split, variables and outputs of the other roots.

## Still to prove while building

- **The zone in another project.** The DNS experiment used one project, and so does the test project. It needs a second one.
- **asyncpg's route to the certificate's name**, through a DNS record or a hosts entry.
- **A reboot** with both firewall rules in place before Docker starts.
- **A long apply that holds the state lock.** [The 78-minute job](spikes/G9.md) kept its state on the runner.

## Risks

- **Organization policies.** A company may forbid public database addresses, external addresses on VMs or outside identity providers. The [sandbox had none of these limits](spikes/G10.md). The runbook lists the policies to check.
- **Container identity is new on every cloud.** If it fails while building, the fallback is one account per host, as on the other clouds. That would need a change to these requirements.
