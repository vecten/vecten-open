# platform/platform-stack Specification

## Purpose
The Docker Compose stack that runs both components on a laptop and on cloud VMs: its services grouped into profiles, the NGINX front door per hostname, how secrets reach it, what differs between the laptop and a VM, and the machines it is sized for.

## Requirements

### Requirement: Compose services are grouped into profiles

The stack SHALL define `platform` (Airflow API server, scheduler, DAG processor, triggerer and log cleaner), `mcp` (MCP server and, for a bound login route, login gate) and `local` (Postgres), with NGINX in every profile. The other services SHALL be bound extensions in their host component's profile. Local up SHALL start the configured components and local profile. A VM SHALL run its assigned components and never the local profile.

#### Scenario: Both components on a laptop

- **WHEN** `up` completes in a project with both components and no bound service
- **THEN** the `platform`, `mcp` and `local` profiles are running: the five platform services, `mcp-server`, `postgres` and `nginx`

#### Scenario: MCP-only on a laptop

- **WHEN** `up` completes in a project whose `components` is `mcp` only
- **THEN** `mcp-server`, `postgres` and `nginx` are running and no Airflow service exists

#### Scenario: Standard profile on VMs

- **WHEN** a project with both components under the `standard` profile is deployed
- **THEN** the platform VM runs the `platform` profile and `nginx`, the MCP VM runs the `mcp` profile and `nginx`, and neither runs `postgres`

#### Scenario: Bound service on the platform host

- **WHEN** a project under `standard` binds one service with `host = "platform"` and is deployed
- **THEN** the service runs on the platform VM and not on the MCP VM

### Requirement: State lives on the managed Postgres

On a VM, Airflow metadata SHALL live in the `airflow` database and MCP state in the `mcp_state` database of the environment's managed Postgres, so a VM holds no state and can be rebuilt. On the laptop the `local` profile's `postgres` SHALL hold Airflow metadata, MCP state and, for Postgres projects, the warehouse.

#### Scenario: VM rebuilt

- **WHEN** a platform VM is destroyed and recreated by `deploy`
- **THEN** Airflow's DAG history, connections and variables are intact after the stack starts

#### Scenario: Laptop state

- **WHEN** a Postgres project runs on the laptop
- **THEN** connectors and dbt use the `local` profile's `postgres` as the warehouse
- **AND** Airflow and the MCP server use databases on the same container

#### Scenario: Laptop Postgres matches the managed one for identity

- **WHEN** the `local` profile's `postgres` starts for a project with `mcp`
- **THEN** it runs the same major version as the managed Postgres, is started with a `log_line_prefix` including `%u` and `%a`, and has the `provisioner`, `impersonator` and `analyst` roles created by its init script

### Requirement: Airflow version and executor

The stack SHALL run Airflow 3.x with the LocalExecutor. The Airflow version SHALL be pinned in the scaffold and change only through a scaffold release applied with `update`.

#### Scenario: Pinned version

- **WHEN** two projects are rendered from the same scaffold version
- **THEN** both run the same Airflow version

### Requirement: NGINX routes by hostname

NGINX SHALL route the Airflow hostname to Airflow and the MCP hostname to the MCP server for its MCP endpoint, OAuth, gate authorization and admin panel. On the MCP hostname, the service gate's start, callback, logout and verify paths SHALL go to the separate gate. A bound service hostname SHALL serve only its bound routes, gate paths and health path, and no service route SHALL be served on `airflow.<domain>` or `mcp.<domain>`. Unknown hosts and paths SHALL be refused. Both built-in names SHALL be issued under every profile and local up SHALL print the started routes.

#### Scenario: Airflow host

- **WHEN** a client requests `https://airflow.<domain>/`
- **THEN** the Airflow UI is served

#### Scenario: MCP host

- **WHEN** a client requests `https://mcp.<domain>/`
- **THEN** the MCP server answers, with the MCP endpoint, login and consent pages and the panel under it

#### Scenario: Host the MCP receives

- **WHEN** a client requests the MCP hostname, on the laptop's `mcp.localhost:8443` or a deployed `mcp.<domain>`, whatever port or letter case its `Host` header carries
- **THEN** NGINX sends the MCP server the configured host, with the port when it is not 443, so the server, which accepts only its issuer's exact host and port, answers rather than refusing with 421

#### Scenario: Service host

- **WHEN** a client requests `https://portal.<domain>/` and `portal` is bound to a service with a route at `/`
- **THEN** the service answers, subject to the route's access

#### Scenario: Other host or path

- **WHEN** a client requests an unknown hostname or a path no component or bound route serves
- **THEN** the request is refused with an HTTP error, not proxied

#### Scenario: Minimal profile routing

- **WHEN** both components and one service run on one VM
- **THEN** one `nginx` routes `airflow.<domain>`, `mcp.<domain>` and the service's hostname to their services on that host

### Requirement: TLS on cloud and locally

On a cloud deployment NGINX SHALL serve HTTPS with a Let's Encrypt certificate for each hostname it serves, SHALL answer the HTTP-01 challenge on port 80, and SHALL redirect every other plain HTTP request to HTTPS. On the laptop it SHALL serve HTTPS with a self-signed certificate.

#### Scenario: Deployed environment

- **WHEN** `https://airflow.<domain>/` or `https://mcp.<domain>/` is opened
- **THEN** the connection is HTTPS with a certificate issued by Let's Encrypt for that hostname

#### Scenario: Plain HTTP

- **WHEN** a client requests `http://airflow.<domain>/`
- **THEN** it is redirected to the HTTPS URL and nothing is served over plain HTTP

#### Scenario: Local stack

- **WHEN** a URL printed by `up` is opened
- **THEN** the connection is HTTPS with a self-signed certificate

### Requirement: Airflow's own login guards the Airflow host

NGINX SHALL pass every path on the Airflow host to Airflow without HTTP authentication of its own, and Airflow's auth manager SHALL require its login for the UI and the API; with password authentication its admin password SHALL come from the secrets provider, not from a file in the project. Airflow's health path `/api/v2/monitor/health` answers without a login, so the ship health poll reads Airflow's own verdict; it answers component states only. The MCP host SHALL NOT add HTTP authentication either, because the MCP server authenticates with its own OAuth flow. NGINX basic auth MUST NOT sit in front of Airflow: Airflow 3's UI sends its token in the `Authorization` header, which basic auth reads as missing credentials, so a browser would be challenged again on every call.

#### Scenario: No credentials

- **WHEN** `https://airflow.<domain>/api/v2/dags` is requested without a token
- **THEN** Airflow answers 401, and `https://airflow.<domain>/` serves Airflow's sign-in

#### Scenario: Health path without credentials

- **WHEN** `https://airflow.<domain>/api/v2/monitor/health` is requested without credentials
- **THEN** Airflow's health answer is served

#### Scenario: Browser sign-in

- **WHEN** Airflow uses password authentication (the default, or `[airflow] auth = "password"`) and a person opens `https://airflow.<domain>/` and signs in as `admin` with `AIRFLOW_ADMIN_PASSWORD`
- **THEN** the UI loads and stays signed in, with no further browser credential prompt

#### Scenario: Credential source

- **WHEN** Airflow uses password authentication and the Airflow admin password is rotated in the secrets provider
- **THEN** the next stack start uses the new password with no project file changed

#### Scenario: MCP host without basic auth

- **WHEN** `https://mcp.<domain>/` is requested without credentials
- **THEN** the MCP server's own login page is served, not a 401 from NGINX

### Requirement: Secrets only through the provider interface

Runtime code in the stack SHALL obtain secrets, connection strings and the log target through the provider interface only. On the laptop the provider SHALL read `.env`; on a cloud it SHALL read the cloud's secrets store, and vecten SHALL write no secret to a file on the VM's disk: a file the stack needs with secret content, such as the Airflow passwords file, SHALL live in a memory-backed directory with owner-only access, rebuilt on every ship and at boot. A secret SHALL reach the disk in two places only: container environments, which the container runtime keeps in a root-only file on the VM's root volume (encrypted on AWS), and, on Scaleway, the VM's own API key, in a root-only file as the `shared/deploy` spec states. DAGs and the MCP server MUST NOT call a cloud SDK directly.

#### Scenario: Retired NGINX password file

- **WHEN** the VM agent prepares runtime files on ship, boot or rollback
- **THEN** it removes any legacy `htpasswd` file from the runtime directory and creates none
- **AND** a platform host still receives the account file Airflow uses for sign-in

#### Scenario: Same DAG in both places

- **WHEN** a sync DAG runs on the laptop and on AWS
- **THEN** the DAG code is identical and only the provider behind it differs

#### Scenario: Secret on Azure

- **WHEN** a DAG on an Azure platform VM asks the provider for `HUBSPOT_API_KEY`
- **THEN** the provider reads `HUBSPOT-API-KEY` from the environment's `platform` Key Vault with the VM's managed identity
- **AND** the VM’s root volume is encrypted on Azure, including the container runtime’s root-only environment file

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

### Requirement: Same images and Compose file, different profiles

The Compose file, the images, the DAGs, the dbt project and the `osi/` documents SHALL be identical on the laptop and on every VM. Only the profiles started, the source of secrets, the source of connection strings, the destination of logs and whether new DAGs start paused SHALL differ. The first four SHALL be determined by `components`, `profile` and the provider, and the last by whether the stack runs on the laptop and by the environment's `dags_paused_at_creation`.

#### Scenario: Shipped project

- **WHEN** `deploy` ships a project that ran locally with `up`
- **THEN** no file under `orchestration/`, `dbt/` or `osi/` differs between the laptop and the VMs

#### Scenario: Logs

- **WHEN** a task runs on the laptop
- **THEN** its logs are in a local Docker volume
- **AND** when the same task runs on a cloud VM its logs are in the environment's object storage bucket

### Requirement: Resource target

The `platform` profile SHALL run within the `small` tier's VM of 2 vCPU and 4 GB, its default; the `mcp` profile SHALL run within the VM class `size` selects. Under the `minimal` profile both Compose profiles SHALL run within one VM of at least 8 GB. Per-person connection pools and the Airflow pool SHALL be capped to the tier's connection budget.

#### Scenario: Default platform VM

- **WHEN** an environment is deployed with default tfvars
- **THEN** the platform VM has at least 2 vCPU and 4 GB of memory
- **AND** the stack starts and completes a sync DAG and a dbt build on it

#### Scenario: MCP VM follows size

- **WHEN** an environment is deployed under the `standard` profile with `size = "medium"`
- **THEN** the MCP VM is the medium entry and serves a compiled metric query within the documented latency with the medium user count connected

#### Scenario: Minimal

- **WHEN** an environment is deployed with `profile = "minimal"`
- **THEN** one VM of at least 8 GB runs both profiles and completes a sync DAG, a dbt build and a compiled metric query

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

### Requirement: An allow-list narrows who reaches the deployed Airflow host

`[airflow] allow` in `vecten.toml` SHALL list the IPv4 or IPv6 networks that may reach `airflow.<domain>` on a deployed host. Each entry SHALL be parsed as a network, a bare address meaning that one address, and normalised to CIDR notation, as `[mcp] admin_allow` is. An entry that is not a network, or that has host bits set, SHALL be refused, and so SHALL a non-empty list in a project without the `platform` component. When the list is non-empty, NGINX on the host serving Airflow SHALL answer every request from another address with 403, except requests for Airflow's health path `/api/v2/monitor/health`, which SHALL stay open to every address, because `ship` polls it from wherever it runs. That opening SHALL admit only `GET` and `HEAD`, answering any other method with 403, and SHALL forward exactly `/api/v2/monitor/health` to Airflow, whatever form of the URI NGINX matched, so a request NGINX normalises onto the path reaches no other Airflow route. When the list is empty, the default, the Airflow server SHALL be rendered exactly as without the setting. The laptop's stack SHALL ignore the list. The certificate challenge and the redirect on port 80, and the MCP host, SHALL be unaffected by it. Airflow's own login SHALL still apply to every address the list admits.

#### Scenario: Address outside the list

- **WHEN** `[airflow] allow = ["203.0.113.0/24"]` is shipped and a client at 198.51.100.7 requests `https://airflow.<domain>/`
- **THEN** NGINX answers 403 and nothing is proxied to Airflow

#### Scenario: Address inside the list

- **WHEN** a client at 203.0.113.9 requests `https://airflow.<domain>/`
- **THEN** Airflow's sign-in is served

#### Scenario: Ship health poll from a runner

- **WHEN** `ship` polls `https://airflow.<domain>/api/v2/monitor/health` from an address outside the list
- **THEN** Airflow's health answer is served, and the ship is judged on it

#### Scenario: Another request through the open health path

- **WHEN** a client outside the list sends `POST /api/v2/monitor/health`, or a GET whose encoded path NGINX normalises to `/api/v2/monitor/health`
- **THEN** the POST is answered 403, and the GET reaches Airflow as `GET /api/v2/monitor/health` and nothing else

#### Scenario: Invalid entry

- **WHEN** `vecten.toml` sets `[airflow] allow = ["10.0.0.1/8"]`
- **THEN** loading the configuration fails with a configuration error naming `airflow.allow`

#### Scenario: Issues from outside the list

- **WHEN** `vecten issues --env <env>` runs from an address outside the list
- **THEN** the Airflow source is reported as unreadable, with the 403 and a pointer to `[airflow] allow`

### Requirement: New DAGs start paused on the laptop, and on a VM when the environment opts in

The laptop's Airflow SHALL start every new DAG paused. On a VM, a new DAG SHALL start unpaused unless the environment's `deploy/envs/<env>.tfvars` sets `dags_paused_at_creation = true`. `ship` SHALL read the setting when it renders the host's Compose file. The setting SHALL be optional and SHALL be `true` or `false`; any other value SHALL be refused. Because Airflow applies the setting only when it first sees a DAG, a DAG that already exists SHALL keep its paused state when the setting changes.

#### Scenario: Default deployed environment

- **WHEN** an environment whose tfvars do not set `dags_paused_at_creation` is shipped
- **THEN** its Airflow services run with `AIRFLOW__CORE__DAGS_ARE_PAUSED_AT_CREATION=False`

#### Scenario: Environment opts in

- **WHEN** `deploy/envs/staging.tfvars` sets `dags_paused_at_creation = true` and a new sync DAG is shipped to staging
- **THEN** the DAG appears paused in staging's Airflow, and no run starts until someone unpauses it
- **AND** an environment whose tfvars do not set it still starts the same DAG unpaused

#### Scenario: Laptop

- **WHEN** `up` starts the stack
- **THEN** every new DAG starts paused

#### Scenario: Invalid value

- **WHEN** the tfvars set `dags_paused_at_creation = "yes"`
- **THEN** `ship` refuses the environment with a configuration error naming the key

### Requirement: Declared secrets reach the component that reads them

Every declared secret SHALL reach its component the way a connector's secret reaches Airflow today. That includes a connector declaration's secrets, an extension manifest's secrets and the names in the top-level `secrets` list of `vecten.toml`. On the laptop the Compose file SHALL pass each declared name other than `MCP_*` to the Airflow services, and each declared `MCP_*` name to `mcp-server`, as `${NAME:-}`, so the stack starts before a secret is set and the read names it. On a VM, the bundle SHALL list the declared names other than `MCP_*` among the secrets the VM agent passes to the platform profile, with no change to the agent. The MCP server SHALL read declared `MCP_*` names from its scope through the provider. A declared name that collides with a variable the stack sets SHALL be refused before the Compose file is written.

#### Scenario: Extension secret on the laptop

- **WHEN** an extension's manifest declares `ACME_API_KEY` and `MCP_ACME_TOKEN`, both are in `.env`, and `vecten up` runs
- **THEN** the Airflow services' environment holds `ACME_API_KEY`, `mcp-server`'s holds `MCP_ACME_TOKEN`, and neither container holds the other's name

#### Scenario: Extension secret on a platform VM

- **WHEN** `ship` builds the platform host's bundle for a project whose extension declares `ACME_API_KEY`
- **THEN** `host.json` lists `ACME_API_KEY` beside the connector secrets, and the started Airflow services hold its value from the `platform` scope

#### Scenario: Collision with the stack

- **WHEN** a manifest declares `LOADER_PASSWORD`
- **THEN** `vecten lock` and `up` exit with the configuration error code naming the secret, and no Compose file is written

### Requirement: Settings and the extension record reach both runtimes

The Airflow services and `mcp-server` SHALL mount `vecten.toml` and `extensions.lock.json` read-only from the project on the laptop and from the bundle on a VM. Each SHALL set `VECTEN_ENV`, `VECTEN_PROJECT_ROOT` and `VECTEN_COMPONENT` (`platform` or `mcp`), so the shared read API resolves settings and secrets with no other input. No setting SHALL be passed as a container environment variable.

#### Scenario: Setting changed on the laptop

- **WHEN** a person changes `[settings.acme-resolution.env.local]` while the laptop stack runs
- **THEN** the next read in a DAG or a tool returns the new value without a rebuild

#### Scenario: Setting changed for prod

- **WHEN** a commit changes `[settings.acme-resolution.env.prod]` and is shipped to prod
- **THEN** prod's containers read the new value, and the previous bundle, if restored, brings back the previous one

### Requirement: A service runs from its host component's project image

Each bound service SHALL run as one Compose service named `svc-<extension>-<service>`, from the project image of its `host` component (the Airflow project image for `platform`, the MCP project image for `mcp`), with the declared command, in the Compose profile of that component, with `restart: unless-stopped`. Its environment SHALL hold `VECTEN_ENV`, `VECTEN_COMPONENT=service`, `VECTEN_SERVICE` (`<extension>.<service>`), `VECTEN_PROJECT_ROOT`, `PORT` and, when a hostname is bound, `VECTEN_PUBLIC_URL` (`https://<hostname>`), and it SHALL mount `vecten.toml` and `extensions.lock.json` read-only, so the shared read API resolves its settings. It SHALL run with the memory and CPU limits of its binding, a limit of 512 processes and threads, every Linux capability dropped and `no-new-privileges` set, as its image's non-root user. When `volume` is declared, the named volume `svc-<extension>-<service>-data` SHALL be mounted at that path, writable by the image's runtime user. No other service SHALL depend on it, and `nginx` SHALL NOT wait for it.

#### Scenario: Bot on the platform host

- **WHEN** `acme-bot`'s service `bot` is bound with `host = "platform"` and the platform host is shipped
- **THEN** `svc-acme-bot-bot` runs from the platform project image in the `platform` profile, with a 256 MB memory limit and its declared command

#### Scenario: No privileges

- **WHEN** a bound service, or a container app, is running and healthy
- **THEN** its main process has no effective, permitted or bounding capability, `NoNewPrivs` is set, and its container's pid limit is 512

#### Scenario: Volume survives a ship

- **WHEN** the service writes a file under its declared volume and the next bundle is shipped
- **THEN** the file is still there after the service restarts

#### Scenario: Broken service

- **WHEN** a service exits at startup and restarts in a loop
- **THEN** `nginx`, Airflow and the MCP server keep serving, and the service's hostname answers 502

### Requirement: Services are isolated from the stack

Each running extension service and container app SHALL join its own Docker network.
Only NGINX SHALL also join that network. The service SHALL publish no host port. Its
environment SHALL contain only its declared secrets within the scopes its host may read and
SHALL exclude cloud credentials and Airflow connections. The shared read API SHALL read
its secrets from its environment. On a VM, the agent SHALL block access from service bridges
to the cloud metadata address.

#### Scenario: Two services on one host

- **WHEN** the project renders a laptop or VM stack with two running services
- **THEN** NGINX joins the default network and both service networks
- **AND** each service joins only its own network

#### Scenario: DAG calls a service directly

- **WHEN** a task in Airflow requests `http://svc-acme-bot-bot:8000/` with a forged `X-Vecten-User`
- **THEN** the name does not resolve on Airflow's network and nothing reaches the service

#### Scenario: Service asks for the instance role

- **WHEN** code in a service on an AWS VM requests `http://169.254.169.254/latest/api/token`
- **THEN** the connection fails and no credential is returned

#### Scenario: Undeclared secret

- **WHEN** service code calls `extension("acme-bot").secret("LOADER_PASSWORD")`
- **THEN** the call fails naming the extension and the secret, on the laptop and on a VM

### Requirement: Routes and their access modes

For each bound route whose hostname the environment serves, NGINX SHALL serve the route's path prefix on that hostname and forward it to the service's port, passing `Upgrade: websocket` and `Connection: upgrade` only when the client's `Upgrade` is `websocket`, in any letter case; any other request, including one asking to upgrade to another protocol such as `h2c`, SHALL be forwarded with `Connection: close` and no `Upgrade`. The Airflow hostname SHALL forward upgrades on the same rule. A route with `websocket = true` SHALL use a one-day read timeout with proxy buffering off; any other route a 300-second read timeout. The request body limit SHALL be the route's `max_body_mb`, 1 MB by default. A `public` route SHALL be forwarded for any client. A `login` route SHALL be forwarded only after the gate admits the request, as the `mcp/mcp-auth` spec states, and SHALL redirect an unauthenticated browser to the gate's sign-in on the same hostname and answer 403 to a person outside the route's groups. A non-empty `allow` SHALL answer 403 to every other address before any gate check, on deployed hosts only. On every service hostname, a path no bound route covers SHALL answer 404 and reach no service, and so SHALL a path whose longest covering declared route is one `vecten.toml` does not bind, even when a bound route's shorter prefix covers it. Route prefixes SHALL be compared case-sensitively: a request whose longest declared prefix compared ignoring case (after NGINX decodes and normalises the path) is not spelled as declared SHALL answer 404 before any route is chosen; a route at `/` SHALL never cause this answer.

#### Scenario: Webhook

- **WHEN** a client posts to `https://bot.<domain>/api/messages` and the route `webhook` is `public`
- **THEN** the request reaches the service with the client's address in `X-Forwarded-For` and no `X-Vecten-*` header

#### Scenario: Person outside the groups

- **WHEN** a person signed in to the MCP and not in `finance` opens a `login` route bound to `["finance"]`
- **THEN** NGINX answers 403 and nothing is forwarded to the service

#### Scenario: Unbound path

- **WHEN** a client requests `https://bot.<domain>/internal/debug` and no route covers it
- **THEN** NGINX answers 404 and nothing is forwarded

#### Scenario: Unbound route under a bound one

- **WHEN** a service declares `/` as `public` and `/admin` as `login`, the project binds only `/`, and a client requests `https://portal.<domain>/admin/users`
- **THEN** NGINX answers 404 and nothing is forwarded

#### Scenario: Case variant of a protected prefix

- **WHEN** a service binds `/` as `public` and `/admin` as `login`, and a client requests `https://portal.<domain>/ADMIN/users` or `/%41dmin/users`
- **THEN** NGINX answers 404 and nothing is forwarded, while `/admin/users` still goes through the gate

#### Scenario: Public route nested under a login route

- **WHEN** a service binds `/admin` as `login` and `/admin/public` as `public`
- **THEN** `/admin/public/x` is served without sign-in, `/admin/x` requires it, and `/ADMIN/public/x` answers 404

#### Scenario: Upgrade to another protocol

- **WHEN** a client sends a request with `Upgrade: h2c` to a route
- **THEN** the service receives the request without an `Upgrade` header, and later requests on that connection still pass through NGINX's checks

#### Scenario: Streamlit WebSocket

- **WHEN** a signed-in person's browser opens the WebSocket of a `login` route with `websocket = true`
- **THEN** the upgrade is admitted by the gate and the connection stays open past five minutes of silence

### Requirement: The gate passes the person's identity, and nothing else may

On every location NGINX renders for a service hostname, it SHALL set `X-Vecten-User`, `X-Vecten-Principal`, `X-Vecten-Name`, `X-Vecten-Groups` and `X-Vecten-Admin` itself: on a `login` route to the values the gate returned for the request, and everywhere else to empty, so the header is not forwarded. No client-sent header of these names, in any letter case, SHALL reach a service. NGINX SHALL remove the gate's cookie from the `Cookie` header it forwards. `X-Vecten-Groups` SHALL list the person's current groups, comma-separated and sorted, and `X-Vecten-Admin` SHALL be `true` or `false`.

#### Scenario: Forged identity on a public route

- **WHEN** a client sends `X-Vecten-User: ada@acme.com` to a `public` route
- **THEN** the service receives no `X-Vecten-User` header

#### Scenario: Forged identity on a login route

- **WHEN** Bob, signed in, sends `x-vecten-user: ada@acme.com` to a `login` route
- **THEN** the service receives `X-Vecten-User: bob@acme.com` only

#### Scenario: Groups change while signed in

- **WHEN** an admin adds Bob to `finance` while Bob has a gate session
- **THEN** Bob's next request on a route bound to `["finance"]` is admitted and carries `finance` in `X-Vecten-Groups`

### Requirement: Service health is served openly and never blocks the front door

Each service SHALL have a Compose health check from its declaration. On a service hostname, NGINX SHALL serve `/_vecten/health` to every address, outside any `allow` list and the gate, admitting `GET` and `HEAD` only (any other method answers 403) and forwarding exactly the declared health path, whatever form of the URI it matched. A service declaring a health command and no health path SHALL have no such location.

#### Scenario: Health from a CI runner

- **WHEN** `ship` requests `https://portal.<domain>/_vecten/health` from an address outside the route's `allow` list
- **THEN** the service's health answer is returned

#### Scenario: Another request through the health path

- **WHEN** a client sends `POST /_vecten/health`, or a GET whose encoded path NGINX normalises to `/_vecten/health`
- **THEN** the POST is answered 403, and the GET reaches the service as a GET of its declared health path and nothing else

### Requirement: Local Airflow password lives in memory

The laptop SHALL persist the Airflow admin password only in the project's `.env`. Airflow SHALL receive its password file on memory-backed storage. Starting an existing project SHALL remove its old generated host password file.

#### Scenario: Rotate a local password

- **WHEN** a person changes the admin password in `.env` and restarts the local stack with `down` and `up`
- **THEN** the UI and loopback API accept the new password and refuse the old password

### Requirement: Clear incoming viewer attribution on service hostnames

NGINX SHALL clear `X-Vecten-On-Behalf-Of` when forwarding a service hostname, including
login, public, gate and health paths.

#### Scenario: An app reports its viewer

- **WHEN** the gate admits a signed-in viewer
- **THEN** the app receives the gate's identity and can set viewer attribution on its own
  authenticated request to the MCP endpoint

### Requirement: Declare Airflow resources

The stack SHALL support project and extension declarations of pools, variable defaults and read-only API accounts. The stack SHALL apply pool sizes and create missing variables on local up and deployed ship. Each viewer account SHALL reference a platform-scoped password secret declared by its owner. Removing the account SHALL prevent new logins. Tokens already issued stay valid until they expire. Updating pool slots SHALL preserve operator settings for the pool description and deferred tasks.

#### Scenario: Existing environment starts with updated declarations

- **WHEN** an operator changes a variable and ships a release increasing the slots of a declared pool
- **THEN** the pool has the declared size and the variable retains the operator's value
- **AND** a declared API account can read the pool and cannot change it

#### Scenario: A declared viewer password is missing

- **WHEN** a local up or ship finds no password for a declared viewer
- **THEN** it SHALL refuse before starting the new stack and name the account and secret
- **AND** a failed ship SHALL keep the previous release serving
- **WHEN** the VM agent starts the current release outside a ship without that password
- **THEN** it SHALL log the account and secret names, omit the account, and start the stack

### Requirement: Independent service gate

A project with a bound login route SHALL run the service-host gate in a separate container using the MCP image. The container SHALL have a dedicated database login and a dedicated network, receive no warehouse or provider secrets, and run on a bridge guarded against metadata access on a VM. Session verification SHALL continue while the MCP process restarts.

#### Scenario: State access is limited to the gate

- **WHEN** the standalone gate connects to the state database
- **THEN** it can read principals, memberships and app admission, spend gate codes and write its own session and logout state. PostgreSQL refuses writes to principals, memberships and the issuer's browser and panel sessions.

#### Scenario: The MCP process stops

- **WHEN** a service receives a valid gate session while the MCP process is down
- **THEN** the gate checks the current state and forwards the same authorized viewer identity

#### Scenario: A new browser signs in

- **WHEN** the browser starts a service login
- **THEN** the gate hands it to the issuer and redeems the resulting one-time code at the service hostname

#### Scenario: Upgrade an environment without a login route

- **WHEN** a deployed project has no bound login route, including an older release with no gate declaration
- **THEN** its VM agent SHALL neither access the gate password nor provision its database role

#### Scenario: Upgrade a split environment with a platform login route

- **WHEN** a deployed platform service has a login route and the MCP runs on a separate VM
- **THEN** the setup host SHALL provision the gate login only on the MCP state database instance, and only the MCP host SHALL pass its password to the gate

### Requirement: Deployed Airflow can use the project's OpenID Connect provider

When `[airflow] auth = "oidc"`, a deployed Airflow SHALL use the configured MCP issuer and administrator email list. It SHALL issue an administrator session only after verifying an ID token, its nonce and a verified email on the list. New projects and existing projects without this setting SHALL retain password login. The laptop SHALL retain password login in either mode.

#### Scenario: Administrator signs in with the configured provider

- **WHEN** a user completes authorization code with PKCE through the configured issuer with a verified administrator email
- **THEN** Airflow issues its normal secure UI cookie for that user

#### Scenario: The identity does not establish admission

- **WHEN** a verified email is absent or outside the administrator list, or the callback fails token or state validation
- **THEN** the user receives no Airflow session

#### Scenario: Automation reads Airflow in OIDC mode

- **WHEN** an API client supplies valid credentials at the Airflow token endpoint
- **THEN** it receives at most viewer access, even when the password previously belonged to the Airflow administrator

### Requirement: Airflow uses the project's OIDC email verification claim

When deployed Airflow uses OIDC, its callback SHALL require the JSON boolean `true`
in the claim named by `[mcp] oidc_email_verified_claim` before matching the email against
`[mcp] admins`.

#### Scenario: A configured administrator signs in with Entra

- **WHEN** a valid ID token contains the listed administrator's email and `xms_edov: true` and the project selects `xms_edov`
- **THEN** Airflow grants an administrator session

#### Scenario: Another verification claim is present

- **WHEN** the selected claim is missing or is not the boolean `true`
- **THEN** Airflow refuses sign-in even if the other supported claim is true
