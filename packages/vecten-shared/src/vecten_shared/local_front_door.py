"""Where the laptop stack's NGINX answers: the published HTTPS port and the MCP's URL on it."""

LOCAL_HTTPS_PORT = 8443
# Also the local MCP's OAuth issuer, whose host and port the server compares Host with exactly.
LOCAL_MCP_URL = f"https://mcp.localhost:{LOCAL_HTTPS_PORT}"
