## Why

Teams on Google Cloud cannot run Vecten Open today: it deploys to AWS, Scaleway and Azure. Release 0.3.0 adds Google Cloud, held to the same requirements as the other three.

## What Changes

- `cloud = "gcp"` becomes a valid answer everywhere the other clouds are: `init`, `bootstrap`, `deploy`, `ship`, `destroy`, `user add-admin`, `secret`, the runtime provider, the VM agent, the runbook and the guides.
- An environment has a Google Cloud project of its own, which the operator creates. No organization role is needed.
- GitHub Actions signs in without a stored key. The deploy account cannot grant roles, and it can write DNS records only in its own domain.
- Containers run under a different account from their host, which no other cloud has yet.
- Postgres runs on Cloud SQL. `destroy` keeps a backup that does not expire.
- The warehouse is Postgres. Snowflake on a Google Cloud host is accepted and covered by render and plan tests, not by a release check. BigQuery is a [separate change](../bigquery-warehouse/tasks.md).

## Impact

Read the [design](design.md) first, then the requirements under `specs/` and the [tasks](tasks.md). Each choice cites an experiment in `spikes/`. The specs that change are `shared/deploy`, `shared/edition-boundary`, `cli/cli-lifecycle`, `cli/scaffold` and `platform/platform-stack`. All four packages change, and `terraform/gcp` is new. AWS, Scaleway and Azure behave as before.
