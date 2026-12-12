# Clarity

> [!WARNING]
> **Work in progress.** This fork is under active development and not yet
> ready for general use. Expect rough edges, missing features (all cloud
> sync backends are unimplemented stubs), and breaking changes.

A private, offline-first personal finance app for Android, iOS, and the web.

Clarity tracks transactions, budgets, savings goals, and recurring subscriptions
across multiple accounts and currencies. Everything is stored locally in SQLite.
Nothing is sent anywhere.

---

## Attribution and licence

Clarity is a derivative work of **[Cashew](https://github.com/jameskokoska/Cashew)**
by James Kokoska, used under the **GNU General Public License v3.0**.

Clarity is likewise licensed under **GPL-3.0** — see [LICENSE](LICENSE). If you
distribute Clarity, in source or binary form, you must keep it under GPL-3.0,
retain this attribution, and make your source available.

### Changes made in this fork

As required by GPL-3.0 §5(a), the significant modifications are:

- **Removed all Google and Firebase integration.** Firebase Auth, Cloud
  Firestore, Google Sign-In, Google Drive backups, the Gmail API, and reCAPTCHA
  Enterprise are gone, along with the upstream Firebase project configuration
  and API keys that were embedded in the web build.
- **Introduced a pluggable backend layer.** Account sign-in, backup storage,
  attachments, shared budgets, and email scanning now sit behind interfaces in
  `budget/lib/struct/backend/syncBackend.dart`. The shipped implementations are
  unconfigured stubs; the UI for these features is intact but inert until a
  backend is registered.
- **Removed the premium tier.** The in-app purchase flow, the upsell page, the
  paywall prompts, and every locked-feature gate are gone. All features are
  unconditionally available.
- **Removed telemetry and upstream links.** In-app feedback is no longer
  transmitted; links to the upstream website, FAQ, store listings, and issue
  tracker have been removed.
- **Upgraded to current toolchains.** Flutter 3.41 / Dart 3.11, and the Android
  build moved from AGP 7.3 / Gradle 7.5 / Java 8 to AGP 8.7 / Gradle 8.11 /
  Java 17, compiling against SDK 36.
- **Rebranded** the application name and identifiers.

The database schema is **unchanged** from upstream, deliberately — see below.

---

## Migrating your existing Cashew data

Your data is portable. Clarity uses the exact same database schema as Cashew
(schema version 46), so a Cashew backup imports directly.

Clarity also installs under a **different application ID**
(`com.clarity.finance` rather than `com.budget.tracker_app`), so it sits
alongside Cashew rather than replacing it. **Do not uninstall Cashew until you
have confirmed your data is in Clarity.**

### Steps

1. **In Cashew:** go to *Settings → Backups → Export database*. This writes a
   `.sqlite` file to your device.
2. Move that file somewhere Clarity can reach it (local storage is fine).
3. **In Clarity:** go to *Settings → Import data file*, pick the `.sqlite`, and
   confirm the overwrite warning.
4. Restart the app when prompted.

Your transactions, budgets, categories, wallets, goals, and **app preferences**
all come across — Cashew stores its settings inside the database, so they travel
with the backup. Settings that Clarity no longer has are ignored harmlessly.

### If your only backup is in Google Drive

Cashew's automatic backups live in Drive's hidden `appDataFolder`, which is
**not visible** in the Google Drive web interface or app. You cannot retrieve
them without Cashew. Open Cashew, go to *Settings → Backups*, and use the
download button next to a backup to save it to your device first.

Do this **before** uninstalling Cashew.

### Older Cashew versions

Backups from any Cashew release back to schema version 9 will be migrated
forward automatically on import. Backups from a *newer* Cashew than this fork
was branched from will not open.

---

## Wiring up your own sync

Clarity ships with no cloud backend. The seams are defined in
`budget/lib/struct/backend/syncBackend.dart`:

| Interface           | Covers                                       |
| ------------------- | -------------------------------------------- |
| `SyncBackend`       | Account sign-in, backup upload/download/list |
| `AttachmentBackend` | Transaction attachments                      |
| `ShareBackend`      | Shared/collaborative budgets                 |
| `MailBackend`       | Email scanning for auto-transactions         |
| `FeedbackBackend`   | In-app feedback (default: discards it)       |

Implement whichever you need and register them at startup:

```dart
configureBackends(
  sync: MySyncBackend(),
  attachment: MyAttachmentBackend(),
);
```

Until then, those code paths raise `BackendNotConfigured`, which the app already
surfaces through its normal error handling. Backup, sync, and shared-budget
screens remain reachable and simply report that the feature is unavailable.
Everything local — transactions, budgets, goals, reports, CSV import/export,
local database export/import — works fully offline with no backend at all.

## The clarity-store (on red)

clarity-server also holds the money records themselves, in Cashew's schema 48 (`store.db` beside
`clarity.db`, or `CLARITY_STORE_DB`), and serves them at `http://127.0.0.1:8796/api/v2/store/`
exactly as [`docs/store-api.md`](docs/store-api.md) pins it. den reaches it as `/api/v1/clarity/*`.
Load it once with `clarity store seed --from PATH` (or `--newest-backup`). The answers' JSON Schema is
`server/clarity_server/store_schema.json` (`x-routes` maps each route to its shape), so den and
den-desk can test their stubs against it. Device scopes: `store` reads, `store-edit` also writes.

den's token is a device token for the device `den`. To mint it, on red:

1. `clarity device pair den --scopes store,store-edit --json` prints a one-time code (valid 10 minutes).
2. Redeem it once, by hand, from red:
   `curl -s http://127.0.0.1:8796/api/v1/pair -H 'Content-Type: application/json' -d '{"code": "<the 8 words>", "name": "den", "platform": "den-fleet", "app_version": "1"}'`
   The answer is `{"token": ..., "device": "den", "scopes": ["store", "store-edit"]}`.
3. Write the token, alone, to `~/.config/den-fleet/clarity-store.token` with mode 0600
   (`install -m 600 /dev/null ~/.config/den-fleet/clarity-store.token`, then paste it in). den reads that
   file on every request. `clarity device revoke den` cuts it off; pairing `den` again replaces it.

### Syncing the phone with the store (scope `sync`)

Clarity's own sync (Cashew's) reaches the store at `/api/v2/sync/` (`upload`, `files`, `file/{id}`), which
needs the device scope `sync`. A phone that is already paired gets it without pairing again. On red:

1. `clarity device list` shows the phone's name (for example `find-n6`) and its scopes.
2. `clarity device grant find-n6 sync` adds the scope; it prints the device's scopes now. It takes effect
   on the phone's next request.
3. `clarity device ungrant find-n6 sync` takes it away again (`clarity device revoke` cuts the phone off
   entirely). Both take any of `backup store store-edit sync`.

A new phone can get it at pairing: `clarity device pair NAME --scopes backup,sync`. The store must be
seeded first (`clarity store seed`); until then every sync route answers 503 `store_not_seeded`.

### The off-box copy on tunnel-bear (`clarity backup`)

`clarity-backup.timer` runs `clarity backup run` and then `clarity backup verify` every hour. Each
verify fetches the newest hourly snapshot of `clarity.db` and of `store.db` and checks that each is at
most 2 h old, passes `integrity_check` and (the store) is schema 48. For `backups/` it lists the remote
once and checks that every stored backup is there with the size it had when last verified. It fetches
and hashes only the backups it has not verified yet, plus any whose size changed. Verified hashes are
kept in `~/backups/clarity/verify-ledger.json`, one entry per remote. Once a week, or with
`clarity backup verify --full`, it fetches and re-hashes every stored backup, which catches a
same-size corruption. Every rsync call retries a dropped link (rc 255, 12, 30, 35) 3 times with a
short backoff. A failure says which kind it was: `link to tunnel-bear dropped` (try again later; this
says nothing about the data) or `off-box copy wrong or missing` (a real problem: a wrong hash, or a
file absent from a listing that succeeded). Verify never writes to the remote.

---

## Look and feel

**Typography.** The default font is **Inter**. It replaced Pixelify Sans, the
pixel display face the retro reskin had made the app-wide default — at the
12–16px the transaction list, amounts and settings rows actually run at, its
square pixels close the counters and it stops being readable. Inter was already
bundled and already the `fontFamilyFallback` behind every `TextFont`, so the
change added no assets. Existing installs are moved by the one-shot
`migratedOffPixelFont` migration in `budget/lib/struct/settings.dart`; the
accent colour (`#433187`, from the app icon) is unrelated and stays.

**Icons.** `budget/assets/categories/` holds **479** category icons at 128×128
RGBA, referenced from the database by filename — a category's `iconName` is a
stored filename, so replacing the artwork must preserve the names or existing
users lose their icons. `budget/lib/struct/iconObjects.dart` carries the search
tags for all 479. `budget/tool/process_pixel_art.py` is the knockout-and-resize
pipeline that produced the current set, and it also enumerates every other
artwork slot (landing, empty states, Android widget art, quick actions,
notification silhouettes).

The category icons are a flat-vector-illustration set rendered with
`flux1-dev-fp8`, installed by `budget/tool/deploy_icons.py`. **The constraint
that governs the job**: these are drawn at roughly 20–40px inside a coloured
chip, so legibility at chip size is the acceptance test, not appearance at
128px.

The app's *other* artwork — onboarding illustrations, empty states, Android
widget art, quick-action shortcuts and notification silhouettes — is still the
2026-08-03 pixel-art set. See `CONTEXT.md`.

---

## Building

```bash
cd budget
flutter pub get
flutter build apk          # Android
flutter build web          # Web
```

Requires Flutter 3.41+ and JDK 17+. Built and verified on Flutter 3.47.5 /
Dart 3.13.4 with JDK 21, against Android SDK 36.

The Android toolchain floors are set by Flutter, not by this project: 3.47.5
requires Gradle ≥ 8.14.0, AGP ≥ 8.11.1 and Kotlin ≥ 2.2.20, and refuses to build
below any of them. Those are the versions pinned in `android/settings.gradle`
and `android/gradle/wrapper/gradle-wrapper.properties`.

Releases are built, signed and published by `bin/release` (repo root): it signs
with `~/.config/clarity/release.jks` (alias `clarity`), publishes
`clarity-<versionName>.apk` and then `latest.json` to `/srv/www/dl/clarity/`, red's
open feed `https://dl.hanquest.com:62280/clarity/`, from which the app updates itself
(Settings → "Check for updates", and a silent check on start).
`bin/release --dry-run --out DIR` builds and signs into DIR only. A release build
without that key is left unsigned; it never falls back to the debug key.

### Tests

```bash
cd budget
mkdir -p /tmp/sqlite-shim
ln -sf /lib/x86_64-linux-gnu/libsqlite3.so.0 /tmp/sqlite-shim/libsqlite3.so
LD_LIBRARY_PATH=/tmp/sqlite-shim flutter test
```

The shim is not optional: `pubspec.yaml`'s native build hook links tests against
the *system* SQLite (the prebuilt download is unreliable here), and the linker
looks for `libsqlite3.so` while Ubuntu ships only `libsqlite3.so.0`.

That system source is scoped to **Linux only** (`source: {linux: system,
default: sqlite3}`): `flutter test` runs as a Linux host build, so it gets the
system library, while every Android build takes the `default` and bundles
package:sqlite3's prebuilt `libsqlite3.so` for each ABI. Android has no SQLite an
app may load, so an APK without it cannot open its database: Clarity 5.5.0
shipped that way (`source: system` for every OS) and froze on the splash.
`bin/release` now refuses such an APK (`NO_SQLITE_IN_APK`), and a startup
failure shows "Clarity could not start" and is written to logcat under the tag
`clarity` (`adb logcat -s clarity`); see `budget/lib/struct/startupGuard.dart`.

One test skips unless pointed at a real database export:

```bash
LD_LIBRARY_PATH=/tmp/sqlite-shim BACKUP=../cashew-db-v48-*.sql flutter test
```

## The den-app hook (5.6.0)

den-app (`com.hanquest.den`, Brian's phone hub) can add and read expenses without opening
Clarity, so a coffee is recorded in two taps. The contract is pinned in den-app
`docs/MONEY.md`, "The hook, as pinned (2026-11-20)"; the full app stays the owner of the data,
its backups and everything advanced.

- **What:** one exported content provider, `content://com.clarity.finance.den`, used only through
  `ContentResolver.call` with seven methods: `hello`, `add`, `remove`, `recent`, `categories`,
  `accounts`, `month`. The request is a JSON string in `arg`; the answer is a Bundle whose one
  string, `json`, is `{"ok": true, ...}` or `{"ok": false, "error": "denied|bad_args|not_found|busy|failed", ...}`.
- **Who may call:** only `com.hanquest.den` signed with den-app's release key (certificate SHA-256
  `1931299e…a7a07`, rotated keys included). The manifest has no permission attribute (the two apps
  have different keys); `DenHookProvider` checks `Binder.getCallingUid()`'s packages and signing
  certificates in code on every call and answers `denied` to anyone else.
- **How it runs:** the call is handed to Clarity's own Dart code (`budget/lib/struct/denHook.dart`):
  the running app's engine when Clarity is open (its lists update at once), otherwise a headless
  Flutter engine on the `denHookMain` entrypoint, with no window. It writes through the same
  `createOrUpdateTransaction` as the add screen. After 10 s the answer is `busy`.
- **The caller's id** (`add` is safe to repeat; `remove` only touches rows that came in through the
  hook) lives in `den_hook_ids.json` next to `db.sqlite`, not in the database: the schema (48), the
  backup and the Cashew import are unchanged.

### Trying it with adb

From the shell this is **denied by design**, in a release build:

```bash
adb shell content call --uri content://com.clarity.finance.den --method hello
# Result: Bundle[{json={"ok":false,"error":"denied",...}}]
```

A **debug** build (`flutter build apk --debug`, or `flutter run`) also lets the adb shell uid in
(`budget/android/app/src/debug/kotlin/.../DenHookBuild.kt`), so the same commands answer:

```bash
adb shell content call --uri content://com.clarity.finance.den --method hello
adb shell content call --uri content://com.clarity.finance.den --method categories --arg '{}'
adb shell content call --uri content://com.clarity.finance.den --method add \
  --arg '{"id":"test-1","amount":3.5,"category":"Dining","title":"adb test"}'
adb logcat -s clarity-den    # ids and error codes only, never amounts or titles
```

### Favorites and suggestions: hook api 2 (5.7.0)

Pinned in den-app `docs/MONEY.md`, "Stage 3 ... favorites, kept in Clarity (hook api 2, Clarity
5.7.0)". `hello` answers `api: 2`; everything above is unchanged. Five more methods on the same
provider, with the same caller check and answer shape:

- `favorites` `{now_ms?}`: `{ok, favorites: [{id, title, income, category, subcategory?, account?,
  usual_amount, uses, last_used_ms}]}`. A favorite has no fixed amount: `usual_amount` is the most
  frequent amount among the transactions that match it (same category, subcategory and title, ignoring
  case and surrounding spaces; ties go to the most recent), null while nothing matches.
- `favorite_save` `{id, category, subcategory?, title, income?, account?}`: a known id is replaced
  (Edit); the same category, subcategory and title as another favorite answers that one; an unknown
  category, subcategory or account, or an empty title, is `bad_args`.
- `favorite_remove` `{id}` (`not_found` for an unknown id).
- `suggestions` `{now_ms?, limit?}` (default 10, at most 30): groups of at least 3 matching transactions
  in the whole history that are not a favorite and were not dismissed, with an opaque stable `key`.
- `suggestion_dismiss` `{key}`: never suggested again.

Both lists put first what is usually entered around `now_ms`: each matching transaction scores
`max(0, 1 - minutes between the two times of day / 120) × (1 same weekday, 0.5 same kind of day
(Mon–Fri or Sat–Sun), 0 otherwise)`; they are sorted by the sum, then by uses, then by the last use.

They are kept in two plain SQLite tables inside `db.sqlite`, `den_favorites` and `den_dismissed`,
created on the first api 2 call. They are not drift tables and the schema stays 48, so the backup
(the whole file) carries them, 5.6.0 restores a 5.7.0 backup without noticing them, and a 5.6.0 backup
or a Cashew import simply starts with none. Nothing in Clarity's own screens shows them.

With a debug build:

```bash
adb shell content call --uri content://com.clarity.finance.den --method suggestions --arg '{"limit":5}'
adb shell content call --uri content://com.clarity.finance.den --method favorite_save \
  --arg '{"id":"fav-1","category":"Dining","title":"adb lunch"}'
adb shell content call --uri content://com.clarity.finance.den --method favorites --arg '{}'
adb shell content call --uri content://com.clarity.finance.den --method favorite_remove --arg '{"id":"fav-1"}'
adb shell content call --uri content://com.clarity.finance.den --method suggestion_dismiss --arg '{"key":"<a key from suggestions>"}'
```

That allowance exists only in the `src/debug` source set; `src/release` and `src/profile` hold a
`DenHookBuild` that allows nobody. `.den/checks/check_den_hook.sh` builds the release APK and
fails if the debug allowance's string is in its dex. Against a release build, exercise the hook
from den-app itself.

## Releasing

`bin/release` builds, signs and publishes the release APK. The version comes from
`budget/pubspec.yaml`'s `version:` (name+build number); bump it before a release.

- `bin/release --dry-run --out DIR` builds and signs into DIR (APK + `latest.json`) and publishes nothing.
- `bin/release [--notes TEXT]` publishes `clarity-<name>.apk`, then `latest.json` last, to `/srv/www/dl/clarity/`.
- Signing key: `~/.config/clarity/release.jks` (alias `clarity`), passwords in `~/.config/clarity/release.env`
  (`CLARITY_RELEASE_STOREPASS`, `CLARITY_RELEASE_KEYPASS`). Brian creates it; keep it out of git and backed up.
- Feed: `https://dl.hanquest.com:62280/clarity/latest.json`; the app updates itself from it.
