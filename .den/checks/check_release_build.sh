#!/usr/bin/env bash
# check_release_build.sh: a release build must not depend on the caller's pub environment.
# Cheap source checks first (bin/release pins ONE pub host, runs `pub get --enforce-lockfile`, names
# LOCK_WOULD_CHANGE), then a lock naming another host must stop bin/release with LOCK_WOULD_CHANGE
# before Gradle starts, then ONE `bin/release --dry-run` (throwaway key, temp HOME, via
# startup_release_apk.sh) with PUB_HOSTED_URL and FLUTTER_STORAGE_BASE_URL unset. After it:
# budget/pubspec.lock byte-identical, lib/<abi>/libsqlite3.so for every ABI that ships libflutter.so
# (arm64-v8a included), and aapt2 reports pubspec.yaml's versionName/versionCode.
# bin/release's log is kept at ~/.local/share/clarity/release-build-check.log (overwritten each run)
# and the APK at ~/.local/share/clarity/release-build-check-out/. Does NOT source flutter_common.sh:
# that exports PUB_HOSTED_URL. Long (one clean release build, ~5-15 min): run it under nohup.
set -euo pipefail
ROOT=$(git rev-parse --show-toplevel)
CHK="$ROOT/.den/checks"
LOCK="$ROOT/budget/pubspec.lock"
KEEP="$HOME/.local/share/clarity"
LOG="$KEEP/release-build-check.log"
OUT="$KEEP/release-build-check-out"
mkdir -p "$KEEP"
export PATH="$HOME/flutter/bin:$HOME/.local/bin:$PATH"
export ANDROID_HOME=${ANDROID_HOME:-$HOME/android-sdk}
export GRADLE_OPTS=${GRADLE_OPTS:--Dorg.gradle.caching=false}
# Fewer parallel workers, so the AAPT2 daemons are not starved when red is busy (2026-12-19 an
# 11-minute ":app_links:verifyReleaseResources ... AAPT2 ... Link timed out" on a loaded box).
case "$GRADLE_OPTS" in *org.gradle.workers.max*) ;; *) GRADLE_OPTS="$GRADLE_OPTS -Dorg.gradle.workers.max=8" ;; esac
unset ALL_PROXY all_proxy
BT=$(ls -d "$ANDROID_HOME"/build-tools/* | sort -V | tail -1)
die() { echo "FAIL: $*" >&2; exit 1; }
T=$(mktemp -d)
cp "$LOCK" "$T/pubspec.lock.orig"
trap 'cp "$T/pubspec.lock.orig" "$LOCK"; rm -rf "$T"' EXIT
[ -f "$ROOT/budget/android/local.properties" ] \
    || printf 'sdk.dir=%s\nflutter.sdk=%s\n' "$ANDROID_HOME" "$HOME/flutter" > "$ROOT/budget/android/local.properties"

VERSION=$(sed -n 's/^version: *\([^ #]*\).*/\1/p' "$ROOT/budget/pubspec.yaml" | head -1)
NAME=${VERSION%%+*} CODE=${VERSION#*+}
echo "pubspec version: $NAME+$CODE"

# 1. Cheap source checks.
REL="$ROOT/bin/release"
hosts=$(sed -n 's/^ *export PUB_HOSTED_URL=\([^ #]*\).*/\1/p' "$REL" | sort -u)
[ "$(wc -l <<<"$hosts")" = 1 ] && [ -n "$hosts" ] || die "bin/release does not pin exactly one pub host (export PUB_HOSTED_URL=...): '$hosts'"
grep -q 'pub get --enforce-lockfile' "$REL" || die "bin/release does not run flutter pub get --enforce-lockfile"
grep -q 'LOCK_WOULD_CHANGE' "$REL" || die "bin/release has no named LOCK_WOULD_CHANGE error"
grep -q 'org.gradle.daemon=false' "$REL" || die "bin/release may reuse a stale Gradle daemon (no -Dorg.gradle.daemon=false)"
lockhosts=$(sed -n 's/^ *url: "\(https:[^"]*\)"$/\1/p' "$LOCK" | grep -v '^https://github.com/' | sort -u)
[ "$lockhosts" = "$hosts" ] || die "budget/pubspec.lock names hosts '$lockhosts', bin/release pins '$hosts'"
echo "ok source: bin/release pins $hosts, enforces the lock, names LOCK_WOULD_CHANGE; the lock names only $hosts"

# 2. A lock naming another host must stop bin/release with the named error before any build.
sed -i "s|url: \"$hosts\"|url: \"https://pub.dev\"|" "$LOCK"
rc=0
env -u PUB_HOSTED_URL -u FLUTTER_STORAGE_BASE_URL bash "$CHK/startup_release_apk.sh" "$T/out-wrong" "$T/wrong.log" || rc=$?
cp "$T/pubspec.lock.orig" "$LOCK"
[ "$rc" != 0 ] || die "bin/release accepted a lock naming https://pub.dev"
grep -q LOCK_WOULD_CHANGE "$T/wrong.log" || { tail -20 "$T/wrong.log"; die "bin/release failed without LOCK_WOULD_CHANGE"; }
! grep -q "Running Gradle task" "$T/wrong.log" || die "bin/release started Gradle with a wrong-host lock"
echo "ok wrong-host lock: bin/release stopped with $(grep -o 'LOCK_WOULD_CHANGE[^;(]*' "$T/wrong.log" | head -1)"

# 3. ONE release build, caller's pub env unset.
echo "== bin/release --dry-run (PUB_HOSTED_URL, FLUTTER_STORAGE_BASE_URL unset), log: $LOG"
rm -rf "$OUT"
env -u PUB_HOSTED_URL -u FLUTTER_STORAGE_BASE_URL bash "$CHK/startup_release_apk.sh" "$OUT" "$LOG" \
    || { tail -40 "$LOG"; die "bin/release --dry-run failed (full log: $LOG)"; }
APK="$OUT/clarity-$NAME.apk"
[ -f "$APK" ] || die "no APK at $APK"
cmp -s "$LOCK" "$T/pubspec.lock.orig" || { diff "$T/pubspec.lock.orig" "$LOCK" | head -20; die "budget/pubspec.lock changed"; }
libs=$(unzip -Z1 "$APK" 'lib/*')
abis=$(sed -n 's|^lib/\([^/]*\)/libflutter\.so$|\1|p' <<<"$libs")
grep -qx arm64-v8a <<<"$abis" || die "APK ships no arm64-v8a Flutter"
for abi in $abis; do
    grep -qx "lib/$abi/libsqlite3.so" <<<"$libs" || die "APK has no lib/$abi/libsqlite3.so"
done
badging=$("$BT/aapt2" dump badging "$APK")
grep -q "versionCode='$CODE'" <<<"$badging" || die "aapt2 versionCode is not $CODE: $(head -1 <<<"$badging")"
grep -q "versionName='$NAME'" <<<"$badging" || die "aapt2 versionName is not $NAME: $(head -1 <<<"$badging")"
echo "ok build: $APK, lock unchanged, libsqlite3.so for $(echo $abis), $(head -1 <<<"$badging")"
echo "PASS: check_release_build"
