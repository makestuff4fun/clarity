#!/usr/bin/env bash
# Acceptance: clarity/store-core, the data half of the clarity-store (docs/store-api.md).
# Hermetic: fake schema-48 databases built in temp dirs from the app's DDL, no phone data, no network.
#   1. server/clarity_server/store.py and server/tests/test_store.py exist;
#   2. the store's own tests (seed, merge, DeleteLog, schema refusal, writes, reads, publish, backup);
#   3. the server's whole suite (server/bin/check) and the protected server-backup check stay green.
set -euo pipefail
ROOT="$(cd "$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")/../.." && pwd)"
cd "$ROOT"
PY=server/.venv/bin/python
[ -x "$PY" ] || { echo "FAIL: $PY missing (run .den/setup.sh)"; exit 1; }
for f in server/clarity_server/store.py server/tests/test_store.py; do
  [ -f "$f" ] || { echo "FAIL: $f missing"; exit 1; }
done

need_tests=(
  test_seed_counts_and_refusal test_seed_cli
  test_merge_newer_wins_and_loser_kept test_merge_older_device_row_loses_but_is_kept
  test_merge_applies_deletelog test_merge_refuses_other_schema_and_changes_nothing
  test_add_idempotent_and_exists test_stale_edit_and_delete test_category_add_edit_in_use
  test_month_view_totals_match_hand_computed test_list_filters_and_cursor
  test_changes_since_one_per_row_and_gone test_restore_conflict_reversible_and_as_add
  test_publish_is_a_schema48_snapshot test_backup_snapshots_store
)
for t in "${need_tests[@]}"; do
  grep -q "^def $t(" server/tests/test_store.py || { echo "FAIL: server/tests/test_store.py lacks $t"; exit 1; }
done

echo "== store tests"
(cd server && .venv/bin/python -m pytest -q -p no:cacheprovider tests/test_store.py) || { echo "FAIL: store tests"; exit 1; }
n=$(cd server && .venv/bin/python -m pytest -q -p no:cacheprovider --collect-only tests/test_store.py | grep -c '::test_' || true)
[ "$n" -ge "${#need_tests[@]}" ] || { echo "FAIL: only $n store tests collected"; exit 1; }

echo "== server suite"
server/bin/check -p no:cacheprovider || { echo "FAIL: server/bin/check"; exit 1; }

echo "== server-backup check (backup.py now also snapshots store.db)"
"$PY" .den/checks/check_server_backup.py || { echo "FAIL: check_server_backup.py"; exit 1; }

echo "store-core: ok"
