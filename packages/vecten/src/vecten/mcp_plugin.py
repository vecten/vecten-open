"""A deployment's plugin: the MCP connection and the `ask` skill, as a marketplace in the project.

Claude Code installs it with `/plugin`; claude.ai and Claude Desktop's Chat tab install it as an
account plugin from the project repository's git URL.
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from vecten_shared.agent_guidance import ANSWER_GUIDANCE
from vecten_shared.records import write_text_atomic
from vecten_shared.versions import VERSIONS

MARKETPLACE_FILE = Path(".claude-plugin") / "marketplace.json"
PLUGINS_DIR = Path("plugins")
PLUGIN_PREFIX = "vecten-"
PLUGIN_MANIFEST = Path(".claude-plugin") / "plugin.json"
MCP_FILE = Path(".mcp.json")
ASK_SKILL = Path("skills") / "ask" / "SKILL.md"
SERVER_NAME = "vecten"
ASK_DESCRIPTION = (
    "Answer questions about the organisation's metrics (revenue, orders, customers and the"
    " like, by period or segment) with Vecten's governed definitions. Use it for any question"
    " about the organisation's own numbers."
)


@dataclass(frozen=True, slots=True)
class WrittenPlugin:
    plugin: str
    marketplace: str
    url: str
    changed: bool


def plugin_name(env: str) -> str:
    return f"{PLUGIN_PREFIX}{env}"


def marketplace_name(project: str) -> str:
    return f"{project}-vecten"


def _json_text(document: object) -> str:
    return json.dumps(document, indent=2) + "\n"


def plugin_files(project: str, env: str, url: str, listed: Sequence[str]) -> Mapping[Path, str]:
    """Every file of the environment's plugin and the marketplace that lists it beside
    `listed`, the plugins already in the project, by path relative to the project root."""
    name = plugin_name(env)
    plugin_dir = PLUGINS_DIR / name
    description = f"Vecten's MCP for {project} ({env}) and the ask skill."
    names = sorted({*listed, name})
    marketplace = {
        "name": marketplace_name(project),
        "owner": {"name": project},
        "description": f"Vecten plugins for {project}: one per environment.",
        "plugins": [
            {"name": each, "source": f"./{(PLUGINS_DIR / each).as_posix()}"} for each in names
        ],
    }
    manifest = {
        "name": name,
        "description": description,
        "version": VERSIONS.vecten,
        "author": {"name": project},
    }
    mcp = {"mcpServers": {SERVER_NAME: {"type": "http", "url": url}}}
    skill = f"---\nname: ask\ndescription: {ASK_DESCRIPTION}\n---\n\n{ANSWER_GUIDANCE}"
    return {
        MARKETPLACE_FILE: _json_text(marketplace),
        plugin_dir / PLUGIN_MANIFEST: _json_text(manifest),
        plugin_dir / MCP_FILE: _json_text(mcp),
        plugin_dir / ASK_SKILL: skill,
    }


def listed_plugins(project_root: Path) -> list[str]:
    """The environment plugins already written in the project."""
    plugins = project_root / PLUGINS_DIR
    if not plugins.is_dir():
        return []
    return sorted(
        entry.name
        for entry in plugins.iterdir()
        if entry.name.startswith(PLUGIN_PREFIX) and (entry / PLUGIN_MANIFEST).is_file()
    )


def write_plugin(project_root: Path, project: str, env: str, url: str) -> WrittenPlugin:
    """Write the environment's plugin into the project, touching only files whose text changes."""
    files = plugin_files(project, env, url, listed_plugins(project_root))
    changed = False
    for relative, text in files.items():
        path = project_root / relative
        if path.is_file() and path.read_text() == text:
            continue
        path.parent.mkdir(parents=True, exist_ok=True)
        write_text_atomic(path, text)
        changed = True
    return WrittenPlugin(plugin_name(env), marketplace_name(project), url, changed)
