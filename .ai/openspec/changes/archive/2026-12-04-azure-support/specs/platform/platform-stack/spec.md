## ADDED Requirements

### Requirement: Runtime code reaches the bucket through one object store

The runtime packages SHALL read and write the environment's bucket through one object-store interface in `vecten_shared`, chosen by the bucket URL's scheme: `s3://<bucket>` on AWS and Scaleway, `az://<account>/<container>` on Azure. The dbt artifact upload and the built-commit read SHALL go through it. On Azure the store and the provider's Key Vault client SHALL sign with the VM's managed identity, and no credential SHALL be configured for them.

#### Scenario: Built commit on Azure

- **WHEN** the MCP server on an Azure VM reads the built commit of an environment whose bucket is `az://<account>/<container>`
- **THEN** it reads `platform/dbt/built_commit` from that container with the MCP VM's identity

#### Scenario: Unknown scheme

- **WHEN** the object store is asked to open a bucket URL whose scheme is neither `s3` nor `az`
- **THEN** it fails naming the two accepted schemes

#### Scenario: S3 unchanged

- **WHEN** the same code runs on an AWS or Scaleway VM
- **THEN** it reads and writes the same keys in the S3 bucket as before

## MODIFIED Requirements

### Requirement: Secrets only through the provider interface

Runtime code in the stack SHALL obtain secrets, connection strings and the log target through the provider interface only. On the laptop the provider SHALL read `.env`; on a cloud it SHALL read the cloud's secrets store, and vecten SHALL write no secret to a file on the VM's disk: a file the stack needs with secret content, such as the Airflow passwords file or the NGINX basic-auth file, SHALL live in a memory-backed directory with owner-only access, rebuilt on every ship and at boot. A secret SHALL reach the disk in two places only: container environments, which the container runtime keeps in a root-only file on the VM's root volume (encrypted on AWS and Azure), and, on Scaleway, the VM's own API key, in a root-only file as the `shared/deploy` spec states. DAGs and the MCP server MUST NOT call a cloud SDK directly.

#### Scenario: Same DAG in both places

- **WHEN** a sync DAG runs on the laptop and on AWS
- **THEN** the DAG code is identical and only the provider behind it differs

#### Scenario: Secret on Azure

- **WHEN** a DAG on an Azure platform VM asks the provider for `HUBSPOT_API_KEY`
- **THEN** the provider reads `HUBSPOT-API-KEY` from the environment's `platform` Key Vault with the VM's managed identity

#### Scenario: MCP server connections

- **WHEN** the MCP server starts on a VM
- **THEN** it obtains the `mcp_state` and warehouse connections through the provider and reads no file on the VM for them

### Requirement: One runtime write, scoped per VM

The only runtime write SHALL be the MCP server rotating the `impersonator` credential at `mcp/impersonator`, as the `shared/deploy` spec states. Each VM's identity SHALL read only its own secret scope and write only its own bucket prefix, apart from the setup host's generated credentials and its reads of each instance's master credential, which the `shared/deploy` spec names. On a VM, Airflow's task logs SHALL go to the `platform/logs` prefix of the environment's bucket, inside the platform VM's prefix: `s3://<bucket>/platform/logs` on AWS and Scaleway, through Scaleway's S3-compatible endpoint there, and on Azure the `platform/logs` prefix of the environment's container, through Airflow's Blob Storage log handler signing with the platform VM's managed identity.

#### Scenario: DAG asks for an MCP secret

- **WHEN** a DAG on the platform VM asks the provider for `mcp/provisioner`
- **THEN** the cloud refuses the read

#### Scenario: Task logs on a VM

- **WHEN** a task runs on the platform VM of an AWS environment
- **THEN** its log is written under `s3://<bucket>/platform/logs` with the VM's own identity

#### Scenario: Task logs on Azure

- **WHEN** a task runs on the platform VM of an Azure environment
- **THEN** its log is written under `platform/logs/` in the environment's container with the VM's own identity, and the Airflow UI reads it back from there
