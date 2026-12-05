#!/usr/bin/env bash
# Acceptance: clarity/purple-icon. Brian, 2026-12-05: "change the app icon to the purple icon used in
# the about page." The launcher icon is the purple lightbulb (budget/assets/icon/icon.png) as an
# adaptive icon built by budget/tool/make_launcher_icon.py. purple_icon.py checks the source tree,
# then a freshly built debug APK.
source "$(dirname "$0")/flutter_common.sh"
RES="$B/android/app/src/main/res"
# 1. the source tree (fast; fails before any build while the icon is still the sprout)
python3 "$CHK/purple_icon.py" --res "$RES"
# 2. the built APK
rm -rf "$B/build/app/outputs/flutter-apk"
(cd "$B" && flutter build apk --debug >"$T/build.log" 2>&1) || die "flutter build apk --debug failed: $(tail -20 "$T/build.log")"
APK="$B/build/app/outputs/flutter-apk/app-debug.apk"
[ -f "$APK" ] || die "no debug APK at $APK"
python3 "$CHK/purple_icon.py" --res "$RES" --apk "$APK" --aapt2 "$BT/aapt2"
echo "purple-icon OK"
