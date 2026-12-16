## ADDED Requirements

### Requirement: vecten mcp plugin writes the deployment's plugin

`vecten mcp plugin --env <env>` SHALL write into the project a plugin marketplace
`.claude-plugin/marketplace.json` named after the project, and a plugin `plugins/vecten-<env>/`
holding an `.mcp.json` that connects to the environment's MCP over HTTP and an `ask` skill
whose body is the guidance the server sends as its instructions. The marketplace SHALL list
every `plugins/vecten-*/` plugin in the project. Running it again with nothing changed SHALL
leave the files as they are. It SHALL refuse a deployed environment without a deploy layer or
the `mcp` component, and SHALL accept `--env local` for the laptop stack.

#### Scenario: Plugin for prod

- **WHEN** `vecten mcp plugin --env prod` runs in a project deployed at `data.acme.com`
- **THEN** `plugins/vecten-prod/.mcp.json` connects to `https://mcp.data.acme.com/mcp` over HTTP
- **AND** `plugins/vecten-prod/skills/ask/SKILL.md` carries the server's guidance
- **AND** the marketplace lists `vecten-prod`

#### Scenario: Second environment

- **WHEN** `vecten mcp plugin --env staging` runs after the prod plugin was written
- **THEN** the marketplace lists `vecten-prod` and `vecten-staging`
