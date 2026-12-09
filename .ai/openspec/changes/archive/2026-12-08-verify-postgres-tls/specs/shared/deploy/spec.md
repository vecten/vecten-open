## ADDED Requirements

### Requirement: Authenticate deployed PostgreSQL servers

Each client connecting to deployed PostgreSQL SHALL verify the server certificate before authentication. AWS RDS and Azure SHALL use hostname and certificate-chain verification. Scaleway managed databases SHALL use their own instance CA. A laptop stack SHALL continue to work with its local PostgreSQL container.

#### Scenario: Upgrade an existing environment

- **WHEN** a project with 0.2.0 Terraform outputs ships the updated stack
- **THEN** the release carries the CA for each managed instance and the setup and runtime clients reconnect using that CA without replacing the database

#### Scenario: Certificate is untrusted

- **WHEN** a deployed connection for setup, backup, administration, Airflow, MCP, dlt or dbt receives an untrusted certificate
- **THEN** the connection fails without retrying in a weaker TLS mode

#### Scenario: Administrator connects through AWS port forwarding

- **WHEN** an administrator connects to RDS through the tunnel on their laptop
- **THEN** the client connects to the loopback address and verifies the certificate against the original RDS endpoint name
