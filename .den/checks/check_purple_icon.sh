#!/usr/bin/env bash
# Acceptance: clarity/purple-icon. Brian, 2026-12-05: "change the app icon to the purple icon used in
# the about page." The launcher icon is the purple lightbulb (budget/assets/icon/icon.png) as an
# adaptive icon built by budget/tool/make_launcher_icon.py. purple_icon.py checks the source tree,
# then a freshly built debug APK.
source "$(dirname "$0")/flutter_common.sh"
RES="$B/android/app/src/main/res"
# 1. the source tree (fast; fails before any build while the icon is still the sprout)
python3 "$CHK/purple_icon.py" --res "$RES"
# 1b. carried over from the retired check_app_icon.sh / app_icon.py (purple-icon superseded them)
MAN="$B/android/app/src/main/AndroidManifest.xml"
grep -q 'android:icon="@mipmap/ic_launcher"' "$MAN" || die "the manifest's android:icon is not @mipmap/ic_launcher"
grep -q 'android:roundIcon="@mipmap/ic_launcher_round"' "$MAN" || die "the manifest's android:roundIcon is not @mipmap/ic_launcher_round"
grep -qE '^flutter_launcher_icons:' "$B/pubspec.yaml" && die "pubspec.yaml has a flutter_launcher_icons section: it would regenerate the launcher icon"
for n in ic_launcher ic_launcher_round; do
    X="$RES/mipmap-anydpi-v26/$n.xml"
    grep -q '<adaptive-icon' "$X" || die "$X is not an <adaptive-icon>"
    grep -q '<inset' "$X" && die "$X insets the icon (the mask would show a square)"
done
ls "$RES"/*/ic_launcher_foreground.png >/dev/null 2>&1 && die "a stale ic_launcher_foreground.png is back in res/"
# 2. the built APK
rm -rf "$B/build/app/outputs/flutter-apk"
(cd "$B" && flutter build apk --debug >"$T/build.log" 2>&1) || die "flutter build apk --debug failed: $(tail -20 "$T/build.log")"
APK="$B/build/app/outputs/flutter-apk/app-debug.apk"
[ -f "$APK" ] || die "no debug APK at $APK"
python3 "$CHK/purple_icon.py" --res "$RES" --apk "$APK" --aapt2 "$BT/aapt2"
echo "purple-icon OK"
