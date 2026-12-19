#!/usr/bin/env bash
# Acceptance: checks-tidy (2026-12-20). Stale pins in old checks, and the retired icon check.
source "$(dirname "$0")/flutter_common.sh"
cd "$CHK"
grep -n "grep -qx 'version: " $(ls *.sh | grep -v '^check_checks_tidy.sh$') && die "an exact-version line is left in .den/checks/*.sh"
for f in check_den_hook check_favorites check_pair_app check_update_progress check_update_place check_startup; do
    grep -q '^version_at_least [0-9.]*+[0-9]*' "$f.sh" || die "$f.sh does not assert 'at least' its version"
done
version_at_least 5.6.0+419   # the helper itself, against today's pubspec
( B=$T; printf 'version: 5.8.0+424\n' >"$T/pubspec.yaml"
  (version_at_least 5.8.0+425) 2>/dev/null && die "version_at_least accepts a lower build number"
  (version_at_least 5.9.0+400) 2>/dev/null && die "version_at_least accepts a lower version name"
  (version_at_least 5.10.0+1) 2>/dev/null && die "version_at_least compares names as text"
  version_at_least 5.8.0+424 )
[ ! -e check_app_icon.sh ] && [ ! -e app_icon.py ] || die "check_app_icon.sh / app_icon.py still exist"
grep -q 'superseded' NOTES.md && grep -q 'check_app_icon.sh.*DELETED' NOTES.md || die "NOTES.md does not say purple-icon superseded the app-icon check"
grep -q 'check_checks_tidy' NOTES.md || die "NOTES.md does not list check_checks_tidy.sh"
grep -q 'flutter_launcher_icons' check_purple_icon.sh || die "check_purple_icon.sh lost the carried-over icon assertions"
grep -qx '__pycache__/' "$ROOT/.gitignore" && grep -qx '.den/checks/__pycache__/' "$ROOT/.gitignore" || die ".gitignore does not cover __pycache__"
for f in check_den_hook check_favorites check_pair_app check_update_progress check_update_place check_startup check_purple_icon check_checks_tidy flutter_common; do
    bash -n "$f.sh" || die "bash -n $f.sh"
done
echo "check_checks_tidy: ok"
