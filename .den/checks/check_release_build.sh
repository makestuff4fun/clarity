#!/usr/bin/env bash
# check_release_build.sh: a release build must not depend on the caller's pub environment.
# Runs `bin/release --dry-run` (throwaway key, temp HOME, via startup_release_apk.sh) twice:
#   1. PUB_HOSTED_URL and FLUTTER_STORAGE_BASE_URL unset (pub's default host, pub.dev)
#   2. PUB_HOSTED_URL=https://pub.dev, FLUTTER_STORAGE_BASE_URL=https://storage.googleapis.com
# and after each requires: budget/pubspec.lock byte-identical, the APK carries lib/<abi>/libsqlite3.so
# for every ABI that ships libflutter.so (arm64-v8a included), and aapt2 reports pubspec.yaml's
# versionName/versionCode. Then a lock naming another host must make bin/release stop with
# LOCK_WOULD_CHANGE before it builds. Does NOT source flutter_common.sh: that exports PUB_HOSTED_URL.
# Long (two clean release builds, ~10-20 min). Run from anywhere in the repo.
set -euo pipefail
ROOT=$(git rev-parse --show-toplevel)
CHK="$ROOT/.den/checks"
LOCK="$ROOT/budget/pubspec.lock"
export PATH="$HOME/flutter/bin:$HOME/.local/bin:$PATH"
export ANDROID_HOME=${ANDROID_HOME:-$HOME/android-sdk}
export GRADLE_OPTS=${GRADLE_OPTS:--Dorg.gradle.caching=false}
# Fewer parallel workers, so the AAPT2 daemons are not starved when red is busy (see run_release).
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

grep -q 'enforce-lockfile' "$ROOT/bin/release" || die "bin/release does not run flutter pub get --enforce-lockfile"
grep -q 'LOCK_WOULD_CHANGE' "$ROOT/bin/release" || die "bin/release has no named LOCK_WOULD_CHANGE error"

check_apk() {   # check_apk LABEL APK
    local label=$1 apk=$2 libs abis abi badging
    [ -f "$apk" ] || die "$label: no APK at $apk"
    cmp -s "$LOCK" "$T/pubspec.lock.orig" || { diff "$T/pubspec.lock.orig" "$LOCK" | head -20; die "$label: budget/pubspec.lock changed"; }
    libs=$(unzip -Z1 "$apk" 'lib/*')
    abis=$(sed -n 's|^lib/\([^/]*\)/libflutter\.so$|\1|p' <<<"$libs")
    grep -qx arm64-v8a <<<"$abis" || die "$label: APK ships no arm64-v8a Flutter"
    for abi in $abis; do
        grep -qx "lib/$abi/libsqlite3.so" <<<"$libs" || die "$label: APK has no lib/$abi/libsqlite3.so"
    done
    badging=$("$BT/aapt2" dump badging "$apk")
    grep -q "versionCode='$CODE'" <<<"$badging" || die "$label: aapt2 versionCode is not $CODE: $(head -1 <<<"$badging")"
    grep -q "versionName='$NAME'" <<<"$badging" || die "$label: aapt2 versionName is not $NAME: $(head -1 <<<"$badging")"
    echo "ok $label: $(basename "$apk"), lock unchanged, libsqlite3.so for $(echo $abis), version $NAME+$CODE"
}

run_release() {   # run_release LABEL ENV...
    local label=$1; shift
    echo "== $label: bin/release --dry-run"
    rm -rf "$T/out-$label"
    if ! env "$@" bash "$CHK/startup_release_apk.sh" "$T/out-$label" "$T/$label.log"; then
        # 2026-12-19: a loaded red timed out AAPT2 links (":app_links:verifyReleaseResources ...
        # AAPT2 ... Link timed out, attempting to stop daemon"). That is the box, not the build:
        # retry once, and only for that message.
        grep -q 'AAPT2 .* timed out' "$T/$label.log" \
            || { tail -40 "$T/$label.log"; die "$label: bin/release --dry-run failed (log above)"; }
        echo "   $label: AAPT2 link timed out (box under load); retrying once"
        cp "$T/pubspec.lock.orig" "$LOCK"; rm -rf "$T/out-$label"
        env "$@" bash "$CHK/startup_release_apk.sh" "$T/out-$label" "$T/$label.log" \
            || { tail -40 "$T/$label.log"; die "$label: bin/release --dry-run failed twice (log above)"; }
    fi
    check_apk "$label" "$T/out-$label/clarity-$NAME.apk"
}

run_release unset -u PUB_HOSTED_URL -u FLUTTER_STORAGE_BASE_URL
run_release pubdev PUB_HOSTED_URL=https://pub.dev FLUTTER_STORAGE_BASE_URL=https://storage.googleapis.com

# A lock from another host must stop the release with the named error, before any build.
sed -i 's|url: "https://pub.flutter-io.cn"|url: "https://pub.dev"|' "$LOCK"
cp "$LOCK" "$T/pubspec.lock.wronghost"
rc=0
env -u PUB_HOSTED_URL bash "$CHK/startup_release_apk.sh" "$T/out-wrong" "$T/wrong.log" || rc=$?
[ "$rc" != 0 ] || die "bin/release accepted a lock naming https://pub.dev"
grep -q LOCK_WOULD_CHANGE "$T/wrong.log" || { tail -20 "$T/wrong.log"; die "bin/release failed without LOCK_WOULD_CHANGE"; }
[ ! -e "$T/out-wrong/clarity-$NAME.apk" ] || die "bin/release wrote an APK from a wrong-host lock"
echo "ok wrong-host lock: bin/release stopped with LOCK_WOULD_CHANGE"
cp "$T/pubspec.lock.orig" "$LOCK"
echo "PASS: check_release_build"
