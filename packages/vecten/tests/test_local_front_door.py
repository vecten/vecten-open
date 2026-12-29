"""The laptop's published HTTPS port has one definition, which every local URL is built from."""

import ast
from pathlib import Path

from vecten.mcp_url import mcp_url
from vecten.stack.compose import local_hostnames
from vecten_shared.config import VectenConfig
from vecten_shared.local_front_door import LOCAL_HTTPS_PORT, LOCAL_MCP_URL

PACKAGES = Path(__file__).resolve().parents[2]
DEFINITION = "vecten-shared/src/vecten_shared/local_front_door.py"


def test_the_port_is_written_in_one_runtime_module():
    port = str(LOCAL_HTTPS_PORT)
    found = {
        str(path.relative_to(PACKAGES))
        for path in PACKAGES.glob("*/src/**/*.py")
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8")))
        if isinstance(node, ast.Constant)
        and isinstance(node.value, int | str)
        and port in str(node.value)
    }
    assert found == {DEFINITION}


def test_nginx_and_the_cli_name_the_same_local_mcp(tmp_path):
    config = VectenConfig.model_construct()
    assert f"https://{local_hostnames()['mcp']}" == LOCAL_MCP_URL
    assert mcp_url(tmp_path, config, "local") == LOCAL_MCP_URL
