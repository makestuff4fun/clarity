#!/usr/bin/env bash
# Acceptance: clarity/phone-sync. Clarity's built-in Cashew sync against clarity-server's /api/v2/sync.
# See NOTES.md (phone-sync). Hermetic: invented rows, invented tokens, servers on loopback only.
#  1. phone_sync_routing_test.dart (fake server): sync-*.sqlite -> /api/v2/sync, backups stay on
#     /api/v1/backups, the "Sync with red" switch starts off (new install and upgrade), a 403/409
#     refusal turns it off with one message, offline leaves it on;
#  2. phone_sync_e2e_test.dart: a real clarity-server with a fake seeded store (phone_sync_server.py);
#     two app databases sync with the app's own code: A's new row reaches B, a store-API edit reaches A,
#     deletes travel (A -> B, and store -> both);
#  3. `bin/release --dry-run` builds the release APK (version 5.8.0), and it bundles libsqlite3.so.
source "$(dirname "$0")/flutter_common.sh"
cd "$ROOT"
PY=server/.venv/bin/python
[ -x "$PY" ] || die "$PY missing (run .den/setup.sh)"
grep -qE '^version: 5\.8\.0\+[0-9]+$' "$B/pubspec.yaml" || die "budget/pubspec.yaml must be version 5.8.0+<build>"

echo "== routing + switch (fake server)"
run_dart_tests phone_sync_routing 10 "$CHK/dart/phone_sync_routing_test.dart"

echo "== end to end through a real clarity-server"
CFG="$T/phone-sync.json"; STOP="$T/phone-sync.stop"
"$PY" "$CHK/phone_sync_server.py" "$CFG" "$STOP" >"$T/server.log" 2>&1 &
SRV=$!
_stop_server() { touch "$STOP"; wait "$SRV" 2>/dev/null || true; }
trap '_stop_server; _cleanup' EXIT
for _ in $(seq 1 300); do
    [ -f "$CFG" ] && break
    kill -0 "$SRV" 2>/dev/null || die "phone_sync_server.py exited: $(tail -20 "$T/server.log")"
    sleep 0.2
done
[ -f "$CFG" ] || die "phone_sync_server.py did not come up: $(tail -20 "$T/server.log")"
export CLARITY_PHONE_SYNC="$CFG"
run_dart_tests phone_sync_e2e 5 "$CHK/dart/phone_sync_e2e_test.dart"
_stop_server

echo "== bin/release --dry-run (never publishes; the APK is left in \$OUT for Brian)"
OUT=${PHONE_SYNC_APK_DIR:-$HOME/.local/share/clarity/phone-sync-release}
rm -f "$OUT/clarity-5.8.0.apk"
bin/release --dry-run --out "$OUT" >"$T/release.log" 2>&1 || die "bin/release --dry-run failed: $(tail -20 "$T/release.log")"
APK="$OUT/clarity-5.8.0.apk"
[ -f "$APK" ] || die "no release APK at $APK: $(tail -10 "$T/release.log")"
# Captured first: `unzip -l | grep -q` under pipefail fails when grep exits early (SIGPIPE).
LIST=$(unzip -l "$APK")
grep -q 'lib/arm64-v8a/libsqlite3.so' <<<"$LIST" || die "the release APK does not bundle lib/arm64-v8a/libsqlite3.so"
BADGE=$("$BT/aapt2" dump badging "$APK" 2>/dev/null || true)
grep -q "versionName='5.8.0'" <<<"$BADGE" || die "the release APK is not versionName 5.8.0"
echo "APK: $APK"
echo "phone-sync: ok"
