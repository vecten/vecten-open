# Design

## Where the guidance reaches the agent

| Route | Reaches | Carries |
| --- | --- | --- |
| Server `instructions` | Every client, with nothing installed | The guidance, once per session |
| `anthropic/alwaysLoad` on `search`, `describe`, `query_metrics` | Clients that honour it (Claude Code documents it) | The answering tools at session start |
| The deployment's plugin | Claude Code (`/plugin`), claude.ai and Claude Desktop's Chat tab (claude.ai account plugins) | The MCP connection and the `ask` skill |

The guidance text lives once, in `vecten_shared.agent_guidance`: the server sends it as its
instructions and `vecten mcp plugin` writes it as the `ask` skill's body.

## Task 2.1: a plugin's MCP connection (checked 2026-12-14)

A plugin whose `.mcp.json` declares `{"type": "http", "url": "https://mcp.localhost:8443/mcp"}`,
installed with `claude plugin install --scope local` from a directory marketplace, connected in
Claude Code 2.1.345 as `plugin:vecten-local:vecten`. `/mcp` ran the same browser sign-in as a
server added with `claude mcp add` (it needs the loopback-port fix of #292), and a question
about net revenue loaded the plugin's `ask` skill on its own and answered through
`query_metrics` with the receipt.

Not checked: claude.ai and Claude Desktop's Chat tab install account plugins from a marketplace
by git URL and connect from Anthropic's cloud, so they cannot reach a laptop stack; this route
is checked against a deployed server.

Settings written by `--scope local` show the shape a project can commit to prompt its
contributors:

```json
{
  "extraKnownMarketplaces": {"<name>": {"source": {"source": "directory", "path": "<path>"}}},
  "enabledPlugins": {"<plugin>@<marketplace>": true}
}
```

## The deployment's plugin

`vecten mcp plugin --env <env>` writes into the project:

```text
.claude-plugin/marketplace.json        # <project>-vecten, listing every plugins/vecten-*/
plugins/vecten-<env>/
├── .claude-plugin/plugin.json
├── .mcp.json                          # {"vecten": {"type": "http", "url": <env's MCP>/mcp}}
└── skills/ask/SKILL.md                # the guidance
```

One plugin per environment, so `vecten-prod` and `vecten-staging` install side by side. The
public `vecten` plugin (builder skills) is a separate marketplace and is not touched. The
command needs a deploy layer except for `--env local`, whose URL is the laptop stack's.
