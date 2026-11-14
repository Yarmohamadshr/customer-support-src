#!/usr/bin/env bash
# One entry point for operating the system (SPEC RUN-1, RUN-2).
# Usage: ./run.sh <command>
set -euo pipefail
cd "$(dirname "$0")"   # backend/

# Local development reads the repository's .env (one level up); on Fly the same names come from secrets.
if [[ -f ../.env ]]; then set -a; . ../.env; set +a; fi

PSQL="${PSQL:-psql}"
if ! command -v "$PSQL" >/dev/null && [[ -x /opt/homebrew/opt/libpq/bin/psql ]]; then
  PSQL=/opt/homebrew/opt/libpq/bin/psql
fi

need() {
  for name in "$@"; do
    [[ -n "${!name:-}" ]] || { echo "missing setting: $name" >&2; exit 2; }
  done
}

reset() {
  need DATABASE_URL CS_TOOLS_DB_PASSWORD CS_API_DB_PASSWORD
  # One transaction: a failure anywhere leaves the database exactly as it was.
  # VERBOSITY=terse keeps statement text (and so any password) out of error output.
  "$PSQL" "$DATABASE_URL" -X -q --single-transaction \
    -v ON_ERROR_STOP=1 -v VERBOSITY=terse \
    -v cs_tools_password="$CS_TOOLS_DB_PASSWORD" \
    -v cs_api_password="$CS_API_DB_PASSWORD" \
    -f db/seed.sql -f db/roles.sql -f db/auth_users.sql
  "$PSQL" "$DATABASE_URL" -X -q -At -c \
    "select 'reset done: ' || (select count(*) from users) || ' users, '
            || (select count(*) from customer_orders) || ' orders, '
            || (select count(*) from actions_log) || ' actions, '
            || (select count(*) from auth.users where raw_app_meta_data ->> 'seed' = 'true')
            || ' login accounts'"
  need MEM0_API_KEY
  local py="${PYTHON:-/opt/miniconda3/envs/customer-support/bin/python}"
  "$PSQL" "$DATABASE_URL" -X -q -At -c "select email from users order by id" \
    | PYTHONPATH=. "$py" -m support.memory
}

TOOLBOX_VERSION=1.15.0

toolbox() {
  need DB_HOST DB_PORT CS_TOOLS_DB_USER CS_TOOLS_DB_PASSWORD SUPABASE_URL
  # Local port 5050: on macOS, port 5000 belongs to AirPlay Receiver. On Fly it is 5000.
  local port="${TOOLBOX_PORT:-5050}"
  echo "MCP Toolbox $TOOLBOX_VERSION on http://127.0.0.1:$port (Ctrl-C to stop)"
  exec npx --yes "@toolbox-sdk/server@$TOOLBOX_VERSION" --config mcp_toolbox/tools.yaml \
    --enable-api --address 127.0.0.1 --port "$port" --disable-reload
}

judge() {
  need ANTHROPIC_API_KEY
  # Port 10002 (SPEC J-1). Python env: the conda env `customer-support` unless PYTHON is set.
  local py="${PYTHON:-/opt/miniconda3/envs/customer-support/bin/python}"
  echo "Security Judge (A2A) on http://${JUDGE_HOST:-127.0.0.1}:${JUDGE_PORT:-10002} (Ctrl-C to stop)"
  PYTHONPATH=. exec "$py" -m judge.server
}

masker() {
  # Port 10003 (SPEC K-1). Code only: needs no API key (Phoenix settings are optional).
  local py="${PYTHON:-/opt/miniconda3/envs/customer-support/bin/python}"
  echo "Data Masker (A2A) on http://${MASKER_HOST:-127.0.0.1}:${MASKER_PORT:-10003} (Ctrl-C to stop)"
  PYTHONPATH=. exec "$py" -m masker.server
}

case "${1:-}" in
  reset) reset ;;
  toolbox) toolbox ;;
  judge) judge ;;
  masker) masker ;;
  deploy|status|stop|destroy|eval|cli)
    echo "./run.sh $1: not built yet (see docs/SPEC.md RUN-1, RUN-2)" >&2; exit 1 ;;
  *)
    echo "usage: ./run.sh reset | toolbox | judge | masker | deploy | status | stop | destroy | eval | cli" >&2; exit 2 ;;
esac
