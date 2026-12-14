# Security policy

Vecten Open holds cloud credentials, warehouse identities and an OAuth server, so we want to
hear about problems privately and first.

## Reporting a vulnerability

Report it through GitHub's private vulnerability reporting on this repository: open the
**Security** tab and choose **Report a vulnerability**. That creates a private advisory only
the maintainers can see. Please do not open a public issue or discussion for a security
problem. We acknowledge a report within five working days and keep you informed until it is
fixed and disclosed.

What counts: anything that lets a person read data outside their own warehouse identity or
their groups' grants, bypass or alter the audit, forge a receipt, reach the control plane or a
VM with the project's credentials, or make the MCP run a write. A deployment made insecure by
a default we ship counts too.

## Known limitations

These are known and planned to change; a report that only restates one of them is not a new
vulnerability, but a way to exploit one beyond what is written here is.

- **The MCP VM can reach the master credentials of the Vecten-managed PostgreSQL instances**,
  on AWS, Azure and Scaleway alike. It is also the database setup host, and the MCP container
  can use its cloud identity, so code running in that container can administer those
  instances: the state instance always, and the warehouse when Vecten manages it.
  With Snowflake or an existing warehouse, the credential gives no administrator access to
  the warehouse. DAG code has the same reach under the `minimal` profile, where it shares
  that VM, and in an environment without `mcp`, where the platform VM is the setup host. The
  firewall rule that keeps extension services and the login gate away from the instance
  metadata service does not cover the Airflow and MCP containers.
- **The AWS deploy role carries `PowerUserAccess`.** Code running with one environment's
  deploy role can reach the other resources in the same account: when `staging` and `prod`
  share an account, code running with the `staging` deploy role can read `prod`'s secrets and
  run commands on its VMs. Use an AWS account dedicated to the project, and one per
  environment where one must not reach the other, as [Deploying to AWS](docs/deploy-aws.md)
  says.

[MCP identity and access](docs/mcp-identity.md#connections-credentials-and-compromise) gives
the details.

## Verifying a release

Each wheel and each image is published with a signed build provenance record, made by the
release workflow through Sigstore. To check that a file or image was built by this
repository's workflow from a tagged commit, run the GitHub CLI:

    gh attestation verify vecten-0.2.0-py3-none-any.whl --repo vecten/vecten-open --signer-workflow vecten/vecten-open/.github/workflows/publish.yml --source-ref refs/tags/v0.2.0
    gh attestation verify oci://ghcr.io/vecten/vecten-mcp:0.2.0 --repo vecten/vecten-open --signer-workflow vecten/vecten-open/.github/workflows/publish.yml --source-ref refs/tags/v0.2.0

Each image also carries an SBOM, listed by
`docker buildx imagetools inspect ghcr.io/vecten/vecten-mcp:0.2.0 --format '{{ json .SBOM }}'`.

## Supported versions

Only the latest 0.x release receives fixes. Pin the minor and upgrade with `vecten update`.

## Answer panels

The [admin panel](docs/admin-panel.md) loads no scripts: its pages are served from the MCP
origin to a browser that holds an admin session, so a script there would act with that
session's authority. An [answer panel](docs/mcp-apps.md) does run a script, and that is
acceptable because it holds no such authority:

- **It is not a page of the MCP origin.** It is an MCP resource, read through an
  authenticated MCP call, and the chat client renders it in a sandboxed frame of the client's
  own choosing. It never receives a token, a cookie or the server's address.
- **It loads nothing and reaches nothing.** Its resource declares a content security policy
  with no connect, resource, frame or base-URI domains, and the document has no external
  reference. A test checks both.
- **It can only ask the client.** Everything it does goes through the client as JSON-RPC
  messages: calling a tool the person can already call, as that person, or telling the
  model which answer it now shows. `answer_card_query`, the one tool only a panel uses,
  refuses any answer that is not the caller's own.
- **It treats every value as text.** Questions, cell values, names and descriptions are
  inserted as text nodes; the card builds no markup, evaluates nothing and makes no links
  from data. A test fails if the file uses a markup, code or link sink.

So a flaw in the card can at worst do what the person could already do in the chat. Panels
are off until an admin turns on `mcp_apps`.

## Scope notes

The MCP treats questions, tool arguments and SQL as untrusted data; a prompt that makes an
agent do something unwise within that agent's own grants is a client-side concern, not a
server vulnerability, unless the server let the agent exceed those grants. Third-party
components (dlt, Apache Airflow, dbt, Postgres, Snowflake) have their own policies; report
their problems to them and tell us if the default configuration we ship makes one worse.
