# MCP Toolbox on Fly (private app cs-toolbox-shr). Official image, same version as run.sh.
# Build from the repository root:
#   fly deploy --config deploy/toolbox.fly.toml --dockerfile deploy/toolbox.Dockerfile --remote-only .
FROM us-central1-docker.pkg.dev/database-toolbox/toolbox/toolbox:1.15.0

COPY backend/mcp_toolbox/tools.yaml /app/tools.yaml

# "::" listens on IPv6 and IPv4; Fly's private network (.internal) is IPv6.
# Settings come from Fly secrets: DB_HOST, DB_PORT, CS_TOOLS_DB_USER, CS_TOOLS_DB_PASSWORD,
# SUPABASE_URL (the login-token issuer, D-27).
CMD ["--config", "/app/tools.yaml", "--enable-api", "--address", "::", "--port", "5000", "--disable-reload"]
