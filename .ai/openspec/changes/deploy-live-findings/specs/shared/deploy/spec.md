## ADDED Requirements

### Requirement: A lost lock race runs again

A Terraform command that fails because it lost a lock race in which it held no lock and changed
nothing SHALL run again, up to three times, five seconds apart. The races are the S3 lock object
gone again before Terraform reads its holder, and, on Azure, `init` of a state blob that does
not exist yet, which takes its lease once without Terraform's lock wait. A lock still held
after the lock wait SHALL fail at once.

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
