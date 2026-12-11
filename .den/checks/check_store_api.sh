#!/usr/bin/env bash
# Acceptance: clarity/store-api, the clarity-store over HTTP at /api/v2/store/ (docs/store-api.md).
# Hermetic: a temp home, made-up schema-48 data, the real server on a free loopback port. See NOTES.md (store-api).
#   1. check_store_api.py: every route through HTTP with a store+store-edit, a store-only and no token;
#      answers validate against server/clarity_server/store_schema.json; every error code in the pin's table;
#      a waiting changes call wakes on an edit within 1 s; 16 waiters max; a 65 KiB body is 413;
#   2. the server's own suite (server/bin/check) stays green.
set -euo pipefail
ROOT="$(cd "$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")/../.." && pwd)"
cd "$ROOT"
PY=server/.venv/bin/python
[ -x "$PY" ] || { echo "FAIL: $PY missing (run .den/setup.sh)"; exit 1; }
"$PY" -c 'import jsonschema' 2>/dev/null || { echo "FAIL: jsonschema missing from the server venv"; exit 1; }

echo "== store-api over HTTP"
"$PY" .den/checks/check_store_api.py || { echo "FAIL: check_store_api.py"; exit 1; }

echo "== server suite"
server/bin/check -p no:cacheprovider || { echo "FAIL: server/bin/check"; exit 1; }

echo "store-api: ok"
