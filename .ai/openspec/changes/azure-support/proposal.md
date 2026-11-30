## Why

A client runs on Azure. Vecten Open deploys to AWS and Scaleway only, so that client can run it
neither with a Postgres warehouse nor with Snowflake. Azure should be a third supported cloud,
held to the same requirements as the other two, in release 0.2.0.

## What Changes

`cloud = "azure"` becomes a valid answer everywhere `aws` and `scaleway` are: `init`, the deploy
layer, `bootstrap`, `deploy`, `ship`, `destroy`, `user add-admin`, `secret`, the runtime
provider, the VM agent, the published images, the runbook and the guides. Both warehouse
combinations ship: Azure with Postgres, and Azure with Snowflake. The edition boundary moves
Azure into Vecten Open.

Where Azure lacks what the other clouds rely on, the design picks a replacement. Object
storage is Blob Storage, which is not S3-compatible, so the runtime gains a storage seam. The
final snapshot on `destroy` becomes a logical dump into a backups container that outlives the
environment. Admin access goes through an opt-in public endpoint, as on Scaleway.

## Impact

[Design](design.md): decisions, approaches, how each part works and what is left to sandbox
spikes. Capabilities whose specs change: `shared/deploy`, `shared/edition-boundary`,
`cli/cli-lifecycle`, `cli/scaffold`, `platform/platform-stack`. Packages touched: all four.
Terraform gains a third root, `terraform/azure`. The live-check tooling gains an Azure account
and two combos.
