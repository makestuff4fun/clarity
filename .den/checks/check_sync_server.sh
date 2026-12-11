#!/usr/bin/env bash
# Acceptance: clarity/sync-server, Cashew's own sync against the clarity-store at /api/v2/sync/ (scope sync).
# Hermetic: a temp home, made-up schema-48 data, the real server on a free loopback port. See NOTES.md (sync-server).
#   1. check_sync_server.py: scope sync + `clarity device grant/ungrant`; phones A and B: A uploads, the store
#      merges, B lists and downloads sync-store.sqlite and sees A's row; a store-API edit and delete reach the
#      snapshot (the delete as a DeleteLog); newer-wins conflicts both ways; schema 47 is 409; the 64 MiB cap;
#   2. the store-api acceptance (check_store_api.sh), which also runs the server suite.
set -euo pipefail
ROOT="$(cd "$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")/../.." && pwd)"
cd "$ROOT"
PY=server/.venv/bin/python
[ -x "$PY" ] || { echo "FAIL: $PY missing (run .den/setup.sh)"; exit 1; }

echo "== sync-server over HTTP"
"$PY" .den/checks/check_sync_server.py || { echo "FAIL: check_sync_server.py"; exit 1; }

echo "== store-api acceptance + server suite"
bash .den/checks/check_store_api.sh || { echo "FAIL: check_store_api.sh"; exit 1; }

echo "sync-server: ok"
