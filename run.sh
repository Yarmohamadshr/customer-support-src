#!/usr/bin/env bash
# One entry point for operating the system (SPEC RUN-1, RUN-2).
# Usage: ./run.sh <command>
set -euo pipefail
cd "$(dirname "$0")"

# Local development reads .env; on Fly the same names come from secrets.
if [[ -f .env ]]; then set -a; . ./.env; set +a; fi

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
    -f db/seed.sql -f db/roles.sql
  "$PSQL" "$DATABASE_URL" -X -q -At -c \
    "select 'reset done: ' || (select count(*) from users) || ' users, '
            || (select count(*) from customer_orders) || ' orders, '
            || (select count(*) from actions_log) || ' actions'"
  echo "memory: not cleared yet (Mem0 clearing is built in Stage 8)"
}

case "${1:-}" in
  reset) reset ;;
  deploy|status|stop|destroy|eval|cli)
    echo "./run.sh $1: not built yet (see docs/SPEC.md RUN-1, RUN-2)" >&2; exit 1 ;;
  *)
    echo "usage: ./run.sh reset | deploy | status | stop | destroy | eval | cli" >&2; exit 2 ;;
esac
