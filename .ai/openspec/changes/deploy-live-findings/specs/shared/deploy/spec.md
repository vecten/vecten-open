## ADDED Requirements

### Requirement: A lost lock race runs again

A Terraform command that fails because it lost a lock race in which it held no lock and changed
nothing SHALL run again, up to three times, five seconds apart. The races are the S3 lock object
gone again before Terraform reads its holder; on Azure, `init` of a state blob that does
not exist yet, which takes its lease once without Terraform's lock wait; and, on Azure, a state
blob whose lease is held but whose lock ID its holder has not written yet, which the lock wait
cannot read. A lock still held after the lock wait SHALL fail at once.

#### Scenario: A deploy straight after a push on Azure

- **WHEN** `vecten deploy` applies while the push's plan holds the state blob's lease and has not
  written its lock ID yet
- **THEN** the apply runs again and the deploy continues

#### Scenario: A first deploy races the push's plan on Azure

- **WHEN** `vecten deploy` initialises a new environment's cloud root while the plan the push
  started holds the lease that writes the empty state
- **THEN** the deploy's `init` runs again and the deploy continues once the plan has written it

### Requirement: One Scaleway database instance per name

vecten finds a Scaleway database instance by the name the module gives it. When the project
holds several instances of that name, deploy, ship and destroy SHALL refuse with exit 4, naming
each instance's ID and status, and `destroy` SHALL refuse before taking any final snapshot. The
runbook SHALL say how to find the instance Terraform's state holds and delete the others.

#### Scenario: A retried create left a duplicate

- **WHEN** the project holds two instances named `<prefix>-warehouse`, one `ready` and one
  `provisioning`, and `vecten destroy --env prod --confirm prod` runs
- **THEN** it exits 4 naming both IDs and statuses, takes no snapshot and destroys nothing

### Requirement: Terraform failures show their error

A failed Terraform step SHALL report the last lines of Terraform's error output, without any
line that may hold a secret: a password, secret, token, credential, private key, `key =` value
or credentials in a URL. When it withholds lines, the message SHALL say how many.

#### Scenario: A destroy blocked by a private network

- **WHEN** `terraform destroy` fails because a private network still has attached resources
- **THEN** `vecten destroy` prints Terraform's error lines naming the private network

### Requirement: The setup host waits for a new master grant

Terraform grants the setup host a managed database's master secret once the instance exists, and
the cloud may apply the grant some time later. When the setup host is refused a master secret it
needs, the agent SHALL read it again every ten seconds for up to two minutes before the ship
fails, naming the secret.

#### Scenario: The first ship of a new environment

- **WHEN** the first ship runs while the host role's new grant on the state instance's master
  secret has not taken effect
- **THEN** the setup waits, reads the secret once the grant applies, and the ship succeeds

### Requirement: A refused warehouse certificate is named

When the MCP cannot log in to a PostgreSQL warehouse because the server's certificate was refused,
its startup error SHALL say why, without naming the host: a certificate that does not name the
host points at `host` under `[warehouse]`; a certificate no trusted CA signed points at
`deploy/warehouse-ca.pem`, or for a managed instance at shipping again for its current CA. Only
`verify-full` checks the name, so a failure under `verify-ca`, as on Scaleway, is never reported
as a name mismatch.

#### Scenario: A host that is not on the certificate

- **WHEN** `[warehouse] host` is an address the self-managed warehouse's certificate does not name
- **THEN** the MCP stops with an error that says its server certificate does not name the host
  and points at `host` under `[warehouse]`, and the ship rolls back
