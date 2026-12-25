#!/usr/bin/env bash
# Acceptance: clarity-sync-switch-reach (2026-12-26). Brian: "there is no option under backups."
# The "Sync with red" switch only lived in the managing backups sheet, reachable from AccountsPage,
# which nothing in the UI opened any more. Now Settings > Backups shows the switch itself (the same
# ClaritySyncSwitch widget BackupManagement uses) and a "Backups on red" row that opens the managing
# backups sheet. Pins: NOTES.md "clarity-sync-switch-reach".
#  1. Source: version at least 5.8.1+425; SettingsPageContent renders SettingsBackupsSection under the
#     "backups" header; BackupManagement uses ClaritySyncSwitch; one turn-on call site; server/
#     and the lock file untouched.
#  2. Widget tests (.den/checks/dart/sync_switch_reach_test.dart): paired, toggle, unpaired, hidden.
#  3. The phone-sync Dart tests (routing + e2e through a real clarity-server), not the APK build.
source "$(dirname "$0")/flutter_common.sh"
cd "$ROOT"
S="$B/lib/pages/settingsPage.dart"
A="$B/lib/widgets/accountAndBackup.dart"

# 1. source
version_at_least 5.8.1+425   # at least what this task shipped
git diff --quiet 76a8292 -- server budget/pubspec.lock || die "server/ or budget/pubspec.lock changed"
content=$(awk '/^class SettingsPageContent /,/^}/' "$S")
grep -A2 'SettingsBackupsSection(' <<<"$content" | grep -q 'header: SettingsHeader(title: "backups".tr()),' \
    || die "Settings does not render SettingsBackupsSection under the Backups header"
grep -q 'children: \[ExportDB(), ImportDB()\],' <<<"$content" || die "the Backups section lost Export/Import"
bm=$(awk '/^class _BackupManagementState /,/^}/' "$A")
grep -q 'ClaritySyncSwitch(' <<<"$bm" || die "BackupManagement does not use ClaritySyncSwitch"
grep -q 'claritySyncWithRed' <<<"$bm" && die "BackupManagement still has its own copy of the switch"
n=$(grep -rn 'turnOnClaritySync()' "$B/lib/widgets" "$B/lib/pages" | wc -l)
[ "$n" -eq 1 ] || die "expected one turnOnClaritySync() call in the UI, found $n"
grep -q 'getBool(_kSyncOn) ?? false' "$B/lib/struct/backend/claritySyncBackend.dart" || die "the switch is no longer off by default"
grep -q '^# clarity-sync-switch-reach' "$CHK/NOTES.md" || die "NOTES.md has no clarity-sync-switch-reach section"
echo "source checks: ok"

# 2. the Settings section and the switch
run_dart_tests sync_switch_reach 6 "$CHK/dart/sync_switch_reach_test.dart"

# 3. the existing phone-sync Dart tests (as check_phone_sync.sh runs them, without the APK)
PY=server/.venv/bin/python
[ -x "$PY" ] || die "$PY missing (run .den/setup.sh)"
run_dart_tests phone_sync_routing 10 "$CHK/dart/phone_sync_routing_test.dart"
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
echo "check_sync_switch_reach: ok"
