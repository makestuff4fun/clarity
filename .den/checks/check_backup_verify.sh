#!/usr/bin/env bash
# Acceptance: clarity/backup-verify (NOTES.md "backup-verify"). Hermetic: a local folder stands in for
# tunnel-bear and fake_rsync/rsync drops connections on demand. Never touches the real remote.
#   1. check_backup_verify.py: incremental verify, retries, link-vs-copy messages, full re-hash;
#   2. the protected server-backup check (it runs server/bin/check too) stays green.
set -euo pipefail
ROOT="$(cd "$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")/../.." && pwd)"
cd "$ROOT"
PY=server/.venv/bin/python
[ -x "$PY" ] || { echo "FAIL: $PY missing (run .den/setup.sh)"; exit 1; }
[ -x .den/checks/fake_rsync/rsync ] || { echo "FAIL: .den/checks/fake_rsync/rsync missing"; exit 1; }

echo "== backup-verify scenarios"
"$PY" .den/checks/check_backup_verify.py || { echo "FAIL: check_backup_verify.py"; exit 1; }

echo "== server-backup check (and server/bin/check)"
"$PY" .den/checks/check_server_backup.py || { echo "FAIL: check_server_backup.py"; exit 1; }

echo "backup-verify: ok"
