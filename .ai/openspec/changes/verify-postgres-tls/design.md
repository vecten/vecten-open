## Design

On the next `vecten ship --env <env>`, the CLI uses the project's existing Terraform outputs to
identify each PostgreSQL instance. It copies the root certificates into the host release
and mounts them read-only in each client container. This works with 0.2.0 outputs and
requires no database replacement or change to the Terraform state.

AWS clients verify the RDS endpoint hostname against the bundled AWS roots. Through the
administrator's tunnel, libpq connects to the loopback address (`hostaddr`) and verifies
the original endpoint (`host`). The bundled PEM comes from the
[AWS RDS global trust store](https://truststore.pki.rds.amazonaws.com/global/global-bundle.pem).
Its SHA-256 is `90a6f1a7978a1b1b096dca6c57511ca48d3b8cf052f8e704baf358f34ea2f21b`.

Azure clients verify the Flexible Server hostname against public roots. On Scaleway, ship
retrieves each instance's CA through the authenticated database API. Clients use
`verify-ca` because the certificate names a private address. The provider contract can
also carry an instance-specific CA for a future provider.

MCP, dlt and dbt receive the mode and CA path from the runtime provider. The VM agent
sets equivalent parameters for Airflow and database setup. For an independently managed
warehouse with a private CA, place its public PEM certificates in `deploy/warehouse-ca.pem`.
Both the CLI and the deployed clients use those certificates.

Restarting or rolling back to a release uses that release's trust files. Rolling back to a
0.2.0 bundle also restores its original Airflow TLS behavior, since its containers have no
CA mount. A client on the updated release fails if its certificate is missing or untrusted.

## Verification

Docker tests exercise trusted and untrusted certificates with the PostgreSQL drivers.
On private AWS RDS, the tagged 0.2.0 MCP state client connected, followed by the updated
clients using a bundle generated from the old outputs format. Airflow, MCP state and
warehouse connections, dlt and dbt all connected with the bundled CA and refused an
unrelated CA. The AWS admin tunnel also refused a mismatched hostname. This check covers
client reconnection. Booting the full candidate images belongs to the release rehearsal.
