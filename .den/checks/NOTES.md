# money-summary: what the check pins (read this before building)

Files: `check_money_summary.py` (the check), `money_fixtures.py` (fixture builder plus the expected
answers, worked by hand). Run from the repo root after `.den/setup.sh`:

    server/.venv/bin/python .den/checks/check_money_summary.py

The check needs no Flutter and no network. It starts the real server only to upload fixtures, the
same way `check_server_backup.py` does. A full run takes about 10 s plus `server/bin/check`.

## Commands (in `server/clarity_server/cli.py`, next to `device` and `backup`)

    clarity money summary [--device NAME] [--today YYYY-MM-DD] [--out PATH]
    clarity money csv     [--device NAME] [--today YYYY-MM-DD] [--month YYYY-MM] [--out PATH]

- Both commands read the server database from `CLARITY_DB` and the backups from `CLARITY_DATA`, the
  same as the other commands.
- **Newest backup.** With `--device`, it is the newest `backups` row for that device. Without it, it
  is the newest row of any device. Rows are ordered by `ts DESC, rowid DESC`. The file is
  `$CLARITY_DATA/backups/<sha256>.sqlite`.
- `--today` defaults to the local date. The check always passes it.
- `summary` prints the JSON object on stdout, and only that: messages go to stderr. It writes the
  same JSON to `--out`, by default `$CLARITY_DATA/money/summary.json`.
- `csv` writes the month's CSV to `--out`, by default `$CLARITY_DATA/money/clarity-YYYY-MM.csv`. The
  month defaults to the month before `--today`.
- **Refusals.** Both commands refuse each of the following with a plain stderr line (no traceback), a
  non-zero exit, and no output file:
  - `CLARITY_DB` missing. The command must not create the DB or the data dir.
  - No backups yet.
  - An unknown `--device`.
  - `PRAGMA user_version` other than **48**. The message names the version it found.

## The seam (records-store delivery is NOT in this task)

- `clarity_server/money.py` must define `summarize(backup_path, *, backup, today)`. It returns the
  summary dict and writes nothing. `backup` is the stored row as `backups._row` gives it (`id`,
  `sha256`, `bytes`, `ts`, `device`). `today` is a `datetime.date`.
- `money.py` must also define `write_summary(summary, out_path)`. This is the only code that writes
  the summary.
- The CLI calls these two functions as `money.summarize(...)` and `money.write_summary(...)`, with
  the module name in front, because the check replaces `money.write_summary` to prove it is the only
  writer.
- den-fleet has not said yet how a job on red writes a den record. When it does, the put goes beside
  or inside `write_summary`, and nothing else changes.

## Read-only

- Open the server DB with `file:...?mode=ro`. SQLite then creates an empty `clarity.db-wal` and
  `-shm` for a WAL database, and the check allows that.
- Open each backup with `mode=ro&immutable=1`, or read a temp copy of it. A WAL-header backup opened
  with plain `mode=ro` leaves `-wal`/`-shm` files in `data/backups/`, and the check fails on that.
  The `old-phone` fixture is a WAL-header file on purpose.
- Every other file under the DB and the data dir must keep its exact bytes and mtime.

## Amount conventions (from tables.dart, exportCSV.dart and the v48 schema; checked against a real v48 file's structure)

- `amount` is REAL. Expenses are stored negative (`income=0`) and income positive (`income=1`).
  Dates are INTEGER unix seconds (drift).
- **Counted rows.** A row counts toward totals when it has `paid=1`, `category_fk != '0'`,
  `objective_loan_fk IS NULL` and `type NOT IN (3,4)` (credit/debt). These are the app's own
  `isNotLoan` and balance-correction filters.
  - Category `"0"` is "Balance Correction". Transfers between accounts are two `"0"` rows, `+x` and
    `-x`, so they never count.
  - Unpaid rows (`paid=0`: upcoming, or repetitive not yet paid) never count.
  - `skip_paid` is ignored. The real data has `skip_paid=1` on ordinary paid rows.
- **Expense or income.** The `income` flag decides. `spent` is minus the sum of the counted expense
  amounts, a positive number. `income` is the sum of the counted income amounts. A refund entered as
  income in an expense category is income: it does not reduce spending.
- **Category.** A row's category is `category_fk`, the main category. Subcategory rows roll up into
  it.

## Time zone (pinned: the process's local zone, i.e. honour `TZ`)

- The phone writes local wall-clock `DateTime`s as unix seconds. Brian's phone and red are both
  Asia/Shanghai.
- Months, days, "today", the last 7 days and every printed datetime use the zone of the process
  running the command. On red that is the system zone. Do not hard-code +08:00.
- The check runs with `TZ=Asia/Shanghai` and once with `TZ=UTC`, which moves the boundary rows
  (`2026-11-01 00:30` and `2026-10-01 00:10`, both +08:00) into the previous month.

## Summary JSON (`schema: 1`); money values are compared to 0.005 and may carry extra keys

    {"schema": 1, "generated_at": ISO+offset, "today": "YYYY-MM-DD", "month": "YYYY-MM",
     "backup": {"id", "sha256", "device", "ts": <stored ts>, "at": ISO+offset, "db_schema": 48},
     "newest_transaction": ISO+offset | null,
     "currencies": [{"currency": "CNY", "spent", "income", "count",
                     "by_category": [{"name", "spent", "count", "other": false}, ..., {"name": "other", ..., "other": true}],
                     "last_7_days": [{"date": "YYYY-MM-DD", "spent"} x 7, oldest first, ending today]}],
     "accounts": [{"name", "currency", "spent", "income", "count"}],
     "budgets": [{"name", "currency", "amount", "spent", "left", "period_start", "period_end"}]}

- **"So far".** Counted rows dated from the 1st of `today`'s month through the end of `today`. A paid
  row dated later this month is not counted.
- **`newest_transaction`** is the newest `date_created` of any `paid=1` row (any category) dated no
  later than the end of today. The card uses it to show how fresh the data is.
- **Currencies.** One block per currency (upper case). The blocks cover every currency of a
  non-archived wallet, even at 0, plus any currency that has counted rows. They are sorted by
  `spent` descending, then by code. **Amounts in different currencies are never added or
  converted.**
- **`count`** is the number of counted *expense* rows.
- **`by_category`** is per currency, sorted by `spent` descending, then by name. It shows the top
  **5**. If any categories remain, one more entry follows: `{"name": "other", "other": true}`, with
  the summed spent and count of the rest. A month with no spending gives `[]`.
- **`accounts`** lists the wallets with at least one counted row this month. They are sorted by
  currency, then `spent` descending, then name.
- **`budgets`** covers non-archived budgets with `income=0` and `added_transactions_only=0`, in the
  `"order"` column's order.
  - **Monthly** (`reoccurrence=3`, `period_length n`): the periods are anchored on the day of
    `start_date`. The current period is the one that contains today; the fixture tests the 1st and
    the 5th.
  - **Custom** (`reoccurrence=0`): the period runs from `start_date` to `end_date`.
  - A budget whose current period does not contain today is left out. Daily, weekly and yearly
    budgets are not pinned.
  - `spent` uses the same counted expense rows, "so far" within the period. Rows count only if they
    are in the budget's currency (`wallet_fk`'s), in `wallet_fks` when that is set, and in
    `category_fks` when that is set. Rows in `category_fks_exclude` are dropped, as are rows whose
    `budget_fks_exclude` lists this budget. `left = amount - spent`, which may be negative.

## CSV (byte-exact golden in `money_fixtures.GOLDEN_OCT_CSV`)

The header is the 17 columns of Brian's real exports from Cashew 6.7.5, the files he files with
invoices:

    account,amount,amount unpaid,currency,title,note,date,income,type,category name,subcategory name,color,icon,emoji,budget,objective,extra

**This is not Clarity's own `exportCSV.dart`.** That file has 15 columns, with no `amount unpaid`
and no `extra`. It also prints `TransactionSpecialType.x`, raw lower-case colours and `.png` icon
names, and exports only paid rows. The task asks for the file that replaces his manual export, so
the check pins the 6.7.5 format. Every rule below was read off the structure of a real 6.7.5 export
(`cashew-2026-11-01-…csv`, 309 rows; no values were copied). Both apps format dates, booleans and
numbers the same way (Dart `toString`).

**Rows**
- Every transaction whose local date falls in the month, paid or not, transfers and loans included.
- Inner-joined to its main category and its wallet.
- Ordered by `date_created DESC`. Ties go to `rowid ASC`; the two legs of a transfer share a
  timestamp.

**Column values**
- `amount`: Dart's `double.toString`, so `-68.0`, `-129.9`, `5000.0`. Python's `repr(float(x))` is
  the same below 1e16. For an unpaid row, `amount` is empty and `amount unpaid` holds the amount.
- `currency`: the wallet's currency in upper case.
- `date`: local `YYYY-MM-DD HH:MM:SS.000`.
- `income`: `true` or `false`.
- `type`: `default` when NULL, else `upcoming`, `subscription`, `repetitive`, `credit` or `debt`.
- `category name`, `color`, `icon` and `emoji` come from the main category. `subcategory name` comes
  from `sub_category_fk`.
- `color`: upper case, so `0XFF42A5F5`. It is empty when NULL.
- `icon`: `icon_name` without its `.png`.
- `budget` comes from `shared_reference_budget_pk`. `objective` comes from `objective_fk`.
- `extra`: `repeat every {period_length} {day|week|month|year}` when both `period_length` and
  `reoccurrence` are set, else empty. Only `1 month` and empty were observed. The plural for n > 1
  is unverified.

**Encoding**
- UTF-8 with no BOM. Records are joined by CRLF with no trailing line break (Dart `csv` 8.0.0
  defaults).
- A field is quoted only if it contains `,`, `"`, CR or LF, or starts or ends with a space. Inside
  quotes, `"` becomes `""`. Python's `csv` module does not quote leading or trailing spaces and adds
  a trailing line break, so write the encoder by hand.
- An empty month gives the header line alone, with exit 0.

## Fixtures (invented rows, real v48 DDL embedded)

- **`main`** (`find-n6`, newest): about 28 rows covering expense, income, a refund-as-income,
  transfers, an unpaid upcoming and an unpaid repetitive row, a credit loan, an objective-loan row,
  a future paid row, a subcategory, two currencies, an archived EUR wallet, three live budgets plus
  one archived, and rows on both month boundaries.
- **`older`** (`find-n6`, older): one row. Using it gives the wrong totals.
- **`empty`** (`old-phone`, uploaded last, WAL header): nothing this month.
- **`v47` / `v49`**: `main` with another `user_version`.

# startup (`check_startup.sh`, 2026-11-20): Clarity must open, or say why it cannot

Clarity 5.5.0 froze on the splash: `hooks: user_defines: sqlite3: source: system` applied to every
OS, so the APK had no `libsqlite3.so`, `constructDb` threw in `main()`, and the empty zone handler in
`captureLogs` swallowed it. Run from the repo root: `bash .den/checks/check_startup.sh` (one release
build, a few minutes, plus `flutter test` on the startup guard).

- **Source checks** (`startup_pubspec.py`, grep): the `source` the hook resolves for `android` (the
  `android` key, else `default`, else the plain string) is not `system`/`process`/`executable`;
  `logging.dart`'s zone handler is not `{}`; `main.dart` runs `runStartup(...)` with a `database`
  step and `onError: handleStartupZoneError`; `bin/release` contains `NO_SQLITE_IN_APK`; version
  `5.5.1+418`.
- **APK**: `startup_release_apk.sh` runs `bin/release --dry-run` with a throwaway key in a temp
  HOME (never the real key, never `/srv/www`). `unzip -l` must list `lib/arm64-v8a/libsqlite3.so`,
  and `libsqlite3.so` for every ABI that has `libflutter.so`.
- **Dart** (`dart/startup_guard_test.dart`, 6 tests, needs only `struct/startupGuard.dart`): a
  throwing essential step shows "Clarity could not start" with the first line, Copy details and Try
  again; a throwing optional step falls back and the app opens; Try again reruns; an uncaught error
  before the first frame shows the screen, after it does not.

---

# den-hook (2026-11-20): what `check_den_hook.sh` pins

Contract: den-app `docs/MONEY.md`, "The hook, as pinned (2026-11-20)". Nothing in it was renamed.
Run: `bash .den/checks/check_den_hook.sh` (about 6-10 minutes; most of it is `bin/release --dry-run`).

## Pins

- **Source:** `den_hook_manifest.py`: `.den.DenHookProvider` exported at `com.clarity.finance.den`,
  no `permission`/`readPermission`/`writePermission`/`grantUriPermissions`; no exported component
  beyond the six Clarity had before (MainActivity, four widget receivers, the notification
  listener); `<queries>` names `com.hanquest.den`. `DenHookCaller.kt` pins the package and
  `DEN_CERT_SHA256 = 1931299e6edfeec066087b128e0af467e702f4e48836fde8df6adbe7f35a7a07`; the
  provider reads `signingCertificateHistory`; `call()` checks `Binder.getCallingUid()` before any
  work. The shell allowance is in `src/debug` only; `src/release` and `src/profile` answer `false`.
  `schemaVersionGlobal = 48`; `tables.dart` never mentions the hook; `denHook.dart` writes through
  `createOrUpdateTransaction`/`deleteTransaction`, matches with `getMainAndSubcategoryFromParams`
  and has no hand-written SQL. `version: 5.6.0+419`.
- **Dart** (`dart/den_hook_test.dart`, >= 12 tests, in-memory FinanceDatabase): hello
  `{ok, version, version_code, api: 1}`; add twice with one id = one row and the same answer;
  sign rule (expense stored negative, income positive, answer positive); names match like the add
  link (exact, case-insensitive, substring; pk first); unknown category/subcategory/account, no
  category, a non-positive amount or no id = `bad_args` with nothing saved and no category made;
  remove of a row not from the hook = `not_found`, remove writes a delete log, a second remove is
  `not_found` and a later add with that id is refused; recent newest first with the caller's id
  (null for Clarity's own rows), limit capped at 100; month in the local zone (rows at 00:30 on the
  1st and 23:00 on the 30th count, 00:01 on the next 1st does not), by_category sorted by spent;
  categories mains in `order` each followed by its subcategories (`parent_pk`); accounts with the
  default; nothing the app prints during a call escapes; the id file survives a new DenHook.
- **JVM** (`DenHookCallerTest`, >= 6, `gradle --offline :app:testReleaseUnitTest`): the pinned
  constants; wrong cert, wrong package, no package, no certs = denied; the shell only with the
  debug allowance; a pinned cert anywhere in a rotation history = allowed. Robolectric is not
  used: its android-all jars are not in the offline gradle cache, so the PackageManager lookup
  (`DenHookProvider.certsOf`) is not under test; the pure rule is.
- **APK:** `clarity-5.6.0.apk`; `libsqlite3.so` for every ABI with `libflutter.so` (check_startup's
  rule, which check_startup.sh itself now fails on only because it pins 5.5.1); the built manifest
  has the authority; the dex carries the pinned digest and NOT `den-hook-debug-shell-allowance`.

## Choices

- **Background path.** `DenHookProvider.call` (binder thread) checks the caller, then
  `DenHookEngine.call` posts to the main looper and waits at most 10 s (`busy` after). If
  MainActivity has attached its engine (`configureFlutterEngine` -> `attachUi`), the call goes to
  the app's own isolate over the MethodChannel `com.clarity.finance/den_hook`: the same
  FinanceDatabase instance does the write, so drift's streams refresh the open lists with no
  restart and there is one writer. Otherwise it starts a headless `FlutterEngine` on the Dart
  entrypoint `denHookMain` (main.dart: preferences, database, settings, backends, time zone; no
  runApp, no activity, so no window comes to the front). Dart registers the channel handler only
  once the database is open; until then the call sees "not implemented" and retries every 100 ms.
  The headless engine is destroyed after 120 s idle or when the app's engine attaches with no
  call in flight. In Dart, `DenHook` queues calls one at a time. After a write `clarityAutoBackup()`
  runs (it throttles itself, as on app open). Every call runs in a zone whose `print` goes
  nowhere, because the app's own code prints rows (deleteTransaction prints the deleted row).
- **Where the id lives.** `den_hook_ids.json` in the app documents directory next to `db.sqlite`:
  `{"v":1,"ids":{"<caller id>":{"pk":"<transactionPk>","removed"?:true}}}`, written to `.tmp`
  and renamed. The pk is a fresh UUID chosen and saved BEFORE the insert (`insert: false` keeps
  it; `createOrUpdateTransaction` then insertOrReplaces), so a retry after a crash between the two
  writes the same row, never a second. A removed id stays as a tombstone so a late retry cannot
  resurrect it. No schema, backup or Cashew-import change; a restored backup just leaves stale
  entries, which answer as "not saved" / `not_found`.
- **Matching.** `resolveDenHookCategory` feeds appLinks.dart's `getMainAndSubcategoryFromParams`
  (pk when the value is an existing pk, else the name) without a title, so it never falls back to
  title matching; then anything unresolved, a subcategory not under the named category, or
  category `"0"` (balance correction) is `bad_args`. Accounts: pk, else `getRelatingWallet`; left
  out = `selectedWalletPk` (what the add link uses), and that one is `default: true` in `accounts`.
- **Shapes.** `recent` is every paid row (not only hook rows), newest first; `month` counts rows by
  the money-summary rules above (paid, category != "0", no objective loan, type not credit/debt)
  and sums amounts as stored: no currency conversion (out of scope), `currency` is the default
  account's. `methodAdded` is `appLink`, an existing value.
- **Not verified (needs a phone):** the headless engine actually starting from a cold process and
  answering inside 10 s; plugins attaching without an activity; no window appearing; the UI
  refreshing while open; `getPackagesForUid`/`GET_SIGNING_CERTIFICATES` for the real den-app
  (package visibility is via `<queries>`); two engines briefly open on one database when the app
  opens while the headless engine is still alive (SQLite locking, not tested).

# pair-app (2026-11-20): what `check_pair_app.sh` pins

Run: `bash .den/checks/check_pair_app.sh` (a few minutes; most of it is `flutter build apk --debug`).
Every way of pairing ends in `redeemProvisionLink` (`lib/widgets/clarityProvision.dart`), the path a
clarity://provision link already took, so success and failure show the same messages.

- **Source:** `android.permission.CAMERA` in the manifest (plus `uses-feature camera required=false`);
  `mobile_scanner` (7.5.x, CameraX + ML Kit) in pubspec.yaml and pubspec.lock; `lib/pages/clarityPairPage.dart`
  titled "Pair with red" with a `MobileScanner(` and a plain message on `permissionDenied`; scan and type
  both pass `redeem: redeemProvisionLink`; one-tap paste via `Clipboard.getData`; `openClarityPairPage` from
  `accountAndBackup.dart` (the login button when not paired) and `onBoardingPage.dart` (last page, when not
  paired); handleProvisionLink still parses with `parseProvisionLink`, as does `lib/struct/clarityPairInput.dart`;
  no print/log of code, token or the raw text in the new files; `version: 5.6.0+420`.
- **Dart** (`dart/pair_app_test.dart`, >= 9): a typed bare code is normalised like red's `normalize_code`
  and redeems against `ClarityServer.kServerUrl`; a typed link uses its code and the default or its red
  `url=`; a scanned link redeems with its base URL; scanned non-Clarity text (a URL, a Wi-Fi QR, plain words)
  is refused as "Not a Clarity pairing code"; a clarity link pointing off red is "Pairing link not usable";
  the form's Pair, scan and paste buttons.
- **APK:** the debug APK carries libsqlite3.so for every ABI that ships libflutter.so, and asks for CAMERA.
- **Not verified (needs a phone):** the camera opening, the permission prompt and its denial screen, and a
  real QR being read off a screen; a real redeem against red from the new screen.
- check_den_hook.sh pins `5.6.0+419`, so it now fails on its version line only.

# pair-server (2026-11-20): what `check_pair_qr.py` pins

Run: `python3 .den/checks/check_pair_qr.py` (seconds). `clarity device pair NAME` gains `--qr` (draw the
clarity://provision link as a QR in the terminal) and `--qr-file PATH` (`.png` or `.svg`, mode 0600: it holds a
live code). Encoder: **segno 1.6.6** (pure Python, no deps), lazily imported in `server/clarity_server/qr.py`.

- **Decoded, not trusted:** the check carries its own QR reader (v1-10: finder/format bits, unmask, block
  de-interleave, Reed-Solomon recomputed, byte mode) and reads the terminal drawing, the PNG pixels and the SVG
  path back into modules; each must decode to exactly the printed (or JSON) link.
- **Unchanged without --qr:** the plain output must match the old three-part text with no block characters.
- **--json:** stdout is one JSON object with exactly `code`, `link`, `expires`; no drawing even with `--qr`.
- **Drawing:** half-blocks (two module rows per line), 4-module light quiet zone, ink where the code is light
  (right on dark terminals; on a tty colours are forced white-on-black, `NO_COLOR` turns that off); v6-M is 49x25.
- **Bad --qr-file** (wrong extension, missing directory) or missing segno: rc 2 *before* a code is minted.
- **segno in the venv:** `.den/server-requirements.txt` needs `segno==1.6.6` (managing agent). Until then the
  check installs it once into `~/.local/share/clarity/check-segno-1.6.6` and sets PYTHONPATH for bin/clarity only;
  `server/tests/test_qr.py` skips without segno.
- **Not verified (needs a phone):** a real camera reading the terminal drawing.

# clarity-favorites (2026-11-23): what `check_favorites.sh` pins

Contract: den-app `docs/MONEY.md`, "Stage 3 ... favorites, kept in Clarity (hook api 2, Clarity 5.7.0)", on
top of "The hook, as pinned (2026-11-20)". Nothing in either was renamed or reshaped.
Run: `bash .den/checks/check_favorites.sh` (about 8-12 minutes; most of it is the den-hook run's
`bin/release --dry-run`).

## Pins

- **Source:** `denHook.dart` dispatches `favorites`, `favorite_save`, `favorite_remove`, `suggestions`,
  `suggestion_dismiss` (to `struct/denFavorites.dart`); `kDenHookApi = 2`; `version: 5.7.0+421`;
  `schemaVersionGlobal = 48` and `budget/lib/database` byte-identical to 5.6.0 (`git diff b5917ba`); no
  change under `lib/pages`, `lib/widgets` or `AndroidManifest.xml` (nothing visible, no new component);
  `den_favorites` created with `CREATE TABLE IF NOT EXISTS`; `denFavorites.dart` neither prints nor logs and
  never writes Clarity's own tables; suggestions group in SQL; README describes api 2.
- **Dart** (`dart/favorites_test.dart`, >= 14 tests, real FinanceDatabase): hello api 2; a new favorite
  with no matches has `usual_amount: null, uses: 0, last_used_ms: null`; a known id replaces (Edit); the same
  category+subcategory+title (any case, surrounding spaces) answers the existing one, while another title
  or another subcategory is another favorite; `bad_args` for unknown category / subcategory / subcategory
  of another category / account, empty or blank title, no id, no category, non-bool income, bad
  `now_ms`/`limit`, with nothing saved and no category made; remove, then `not_found`; usual_amount =
  most frequent, ties to the most recent; suggestions need 3 rows, skip favorites, keeping one
  (favorite_save with its fields) removes it, removing the favorite brings the same key back; dismiss
  holds across new rows and a new DenHook; the order cases (below); 20,000 rows under 2 s each on the
  host; both backup directions (below); nothing printed.
- **api 1:** `check_den_hook.sh` is run from a patched copy in a temp dir, changed ONLY where the
  contract changes it: its version pins (`5.6.0+419` -> `5.7.0+421`, `clarity-5.6.0.apk` ->
  `clarity-5.7.0.apk`) and the hello test's `"api": 1` -> `"api": 2` (exactly 2 lines of
  `den_hook_test.dart`). Everything else, the JVM caller tests and the release APK (bin/release
  --dry-run with a throwaway key; check_startup's libsqlite3.so-per-ABI rule) runs as written. The
  protected original cannot pass as is: it already failed on main at `5.6.0+420`, and api 2 changes hello.

## Choices

- **Where they are kept: two plain SQLite tables inside db.sqlite**, `den_favorites(id PK, title,
  title_key, income, category_fk, sub_category_fk, wallet_fk, saved_ms)` and `den_dismissed(key PK,
  dismissed_ms)`, created with `CREATE TABLE IF NOT EXISTS` at the start of every api 2 call. Not drift
  tables, no schema step, `user_version` stays 48. Why: the backup to red is the whole file's bytes
  (`clarityAutoBackup` -> `getCurrentDBFileInfo`) and a restore replaces the file, so the tables travel
  both ways with no code in the backup path. A drift table would need schema 49, and 5.6.0 cannot open a
  file newer than its schema (README "Older Cashew versions"), which breaks the hard rule. The settings
  JSON (which does travel) was the other candidate; it lives in SharedPreferences and is copied into the
  file only before a backup, and SQL could not group against it. The side file `den_hook_ids.json` is
  not in the backup at all. Proven by tests: (a) a 5.7.0 file with favorites and a dismissal, copied and
  opened by `FinanceDatabase` exactly as 5.6.0 has it (lib/database unchanged, pinned), is user_version
  48, `integrity_check` ok, every row of transactions/categories/wallets/budgets/objectives identical,
  den tables still in the file, and back in 5.7.0 the favorite and the dismissal are there; (b) a 5.6.0
  file (no den tables, which is also what a Cashew import yields after drift's own migration) opened by
  5.7.0: favorites `[]`, suggestions found, a save works, those five tables byte-for-byte unchanged,
  still 48; (c) tables dropped under a live hook (a restore while open) are recreated, not an error.
  A failed `CREATE TABLE` touches nothing of 5.6.0's: there is no migration. Writes to these two tables
  are hand-written SQL in denFavorites.dart; transactions are never written by api 2.
- **Matching:** same `category_fk`, same `sub_category_fk` (NULL = NULL), and `lower(trim(name))` equal
  (trim of space, tab, CR, LF), computed in SQLite for both sides so they always agree. "Taxi to JHH" and
  "taxi to jhh " are one; "Taxi to JHH airport" is another; nothing is merged by similarity. Limit: SQLite's
  `lower()` folds ASCII only (Chinese titles have no case; "É"/"é" stay apart). Rows used: paid, category
  not "0", non-blank title. Account and income are not part of the match; a suggestion's title, income
  and account are those of its newest row.
- **Order:** per matching transaction, `closeness × day`: closeness = `max(0, 1 - d/120)` with d the
  minutes between its time of day and now's (wrapping midnight), so only ±2 h counts; day = 1 same
  weekday, 0.5 same kind of day (Mon-Fri vs Sat-Sun), 0 otherwise. Sorted by the sum, then uses, then
  last use (favorites with nothing then by newest saved). The sum means a habit entered often near now
  beats a rare one. Time of day uses now's UTC offset for the whole history (no DST in his zone; in a DST
  zone a summer row reads one hour off in winter). Tested: 4 weeks of taxi to JHH 08:00 Mon-Fri (20),
  taxi home 19:00 Mon-Sat (24), lunch 12:30 Mon-Fri (20), market Sunday 12:00 (4): Tue 08:00 -> taxi to
  JHH first, Tue 19:00 -> taxi home, Tue 12:30 -> lunch, Sunday 12:30 -> market, taxi home, lunch, taxi
  to JHH; 03:00 (nothing near) -> frequency.
- **Cost:** one `GROUP BY category, subcategory, key` over transactions with the score computed per row
  in SQL, then per shown group two small queries (latest row; usual amount `GROUP BY round(abs(amount),2)
  ORDER BY count DESC, last DESC`). No index added (that would change the file 5.6.0 opens, harmlessly,
  but it was not needed). Measured in the test, 20,000 generated rows, 500 titles, this build host:
  suggestions(limit 30) 182 ms, favorites(10) 60 ms. The bound asserted is 2 s, a 5x margin under 10 s.
- **Not verified (needs a phone):** the real timing on a mid-range phone; the five methods through the
  provider and a headless engine with Clarity closed (the same channel as api 1, but not run on a device);
  the backup actually uploaded to red carrying the tables and a restore from red bringing them back
  (proven on the file, not through the server); den-app's host and Money 1.1.0 against this build.

# clarity-update-progress (2026-11-24): what `check_update_progress.sh` pins

Brian, after updating to 5.7.0: "clarity updater didn't show download [progress] and speed like our other
apps". Clarity 5.7.1+422 shows the download the way den-app's UpdateSection / DownloadProgress.kt do, in
Clarity's own popup. Run: `bash .den/checks/check_update_progress.sh` (long: check_self_update.sh and the
den-hook run inside check_favorites.sh each do a `bin/release --dry-run`).

## Pins

- **Source:** `version: 5.7.1+422`; `budget/lib/struct/update/updateChecker.dart`, `budget/android`,
  `server/` and `dart/update_checker_test.dart` byte-identical to 5.7.0 (`git diff 1c00192`): the check,
  the feed, the sha256 rule, the install channel and signing are unchanged; `settingsPage.dart` gains
  exactly one line (`if (selfUpdateSupported) updateProgressInSettings(),`); `UpdateProgressRules`
  holds `tickMs = 500`, `smoothWindowMs = 3000`, `stallMs = 5000`; the new files neither print nor log.
- **Dart** (`dart/update_progress_test.dart`, >= 20 tests, fake clock, a local `HttpServer` on 127.0.0.1):
  formatting; the smoothed speed (an idle half-second does not drop it to 0); time left absent before 2 s
  and two samples, then remaining / speed; progress events with done 100000 of total 300000 at a pause,
  then verified, installed, sha256 equal; a stall shown at exactly 5000 ms (not 4999) with the bytes kept,
  then verified; a stall then bytes again goes back to `downloading` at 150000 of 300000; 60 s without a
  byte fails the attempt and keeps the partial file; a dropped connection at 120000, then Retry sends
  `Range: bytes=120000-`, gets 206 and the result passes sha256; a server ignoring Range answers 200 and
  the file is rewritten from 0 (`restarted`), passing sha256; a corrupted 120000-byte partial file is
  resumed, fails sha256, both files are deleted, nothing installed, and Retry then downloads it whole; a
  wrong sha256 in the feed leaves nothing on disk; Cancel removes the partial file and clears the block;
  not allowed to install: the verified APK waits behind Install, which hashes it again (a file changed
  after verification is deleted and never handed over); plain http to anything but loopback is refused.
  Widget tests: the five things while downloading (bar value, "36%", "42.1 / 116.6 MB", "1.2 MB/s",
  "about 1 min left"), no speed / time left before they exist, "Waiting for the network" with the size
  kept, the failed line with Retry, the verified state, the permission line with Install, idle shows nothing.
  The test sets `HttpOverrides.global = null`: the widget binding otherwise answers every HttpClient with 400.
- **check_self_update.sh** runs as written (it pins no version).
- **check_favorites.sh** runs from a patched copy changed ONLY where 5.7.1 changes it (8 lines): its
  version pins (`5.7.0+421` -> `5.7.1+422`, `clarity-5.7.0.apk` -> `clarity-5.7.1.apk`, both in its own
  greps and in the den-hook copy it makes), the source path, and its "no screen changed since b5917ba"
  rule, which excludes `settingsPage.dart` (the one-line change above is pinned instead). Through it
  check_den_hook.sh, `bin/release --dry-run` with a throwaway key and check_startup's libsqlite3.so-per-ABI
  rule run as written. The protected original cannot pass as is: it pins 5.7.0+421 and "nothing visible".

## Choices

- **Where the block lives:** one `UpdateDownloader` for the whole app (a top-level object in
  `updates.dart`, not in a widget), so leaving Settings, opening another page or rotating neither stops nor
  restarts it. Tapping Update opens a popup (`openPopupCustom`, Clarity's popup) with the live block and a
  Close button; closing it (or tapping outside) leaves the download running. The same block sits in
  Settings directly under "Check for updates" while anything is going (downloading, waiting, failed, or
  verified waiting for permission) and is absent otherwise. "Later" is unchanged.
- **A second tap on "Check for updates" while a download runs** (or waits for Retry / Install) does not
  check again: it reopens the popup showing where it is.
- **Smoothing:** den-app's rule. Samples are taken on each tick (every 500 ms); the speed is the bytes
  received over the last 3 s (the oldest sample still covering the window) divided by the time since it.
  Time left = remaining / that speed, shown only after 2 s of transfer and two samples, and not while
  stalled. A stall clears the samples, so after it the speed and time left start again rather than
  averaging the dead seconds.
- **Stall threshold: 5 s** without a byte -> "Waiting for the network", bytes kept, bar kept (den-app uses
  3 s; on his link 3 s gaps are ordinary, so 5 s says it only when it is real). **60 s** without a byte the
  attempt is dropped and shown failed, so Retry appears instead of waiting forever.
- **Rounding:** sizes in decimal MB with one decimal ("42.1 / 116.6 MB", as Android shows file sizes);
  speed "1.2 MB/s" from 1 MB/s, whole "340 KB/s" below; percent floored (never 100% before the end); time
  left "about N min left" from 60 s (minutes rounded), else "about N s left" rounded up to 5 s.
- **Resume and verification:** the partial file is `clarity-<version>.apk.part` in the app's temp dir.
  Retry (and a restart of the same version) sends `Range: bytes=<size on disk>-`; only a 206 whose
  `Content-Range` starts at exactly that byte is appended; a 200 rewrites from 0; a 416 deletes and starts
  over. Whatever the path, the whole finished file must have the size the server gave and the sha256 from
  latest.json (hashed over the whole file, not only the new bytes); only then is it renamed to `.apk` and
  handed to the unchanged install channel. A mismatch deletes both files. Install after "Allow Clarity to
  install apps" hashes the `.apk` again before handing it over. The Android side still verifies the
  signature as before. `UpdateChecker.download` (protected test) is unchanged and no longer called.
- **The partial file across an app restart: kept**, for the same version only (files of any other version
  in that dir are deleted on start). On his link a 117 MB file can take many minutes; resuming is safe
  because sha256 decides. Android may clear the temp dir under storage pressure; then it starts over.
- **Cancel** stops the request and deletes the `.part` and any `.apk`, and the block disappears.
- **No new dependency;** `pubspec.lock` unchanged.
- **Not verified (needs a phone):** the popup and Settings block on the real screen and theme; red's nginx
  actually answering 206 to a Range request (tested against a local server only); the 500 ms repaint
  while Settings stays open; rotation and moving between pages during a real download; the install
  prompt and the "Allow Clarity to install apps" -> Install path on Android 16; speed and stall behaviour
  over his real link.

# clarity-update-place (2026-11-24): what `check_update_place.sh` pins

Brian, from his phone, after updating Clarity by hand: "also I don't see a way to check for updates". It
existed only as a tile on the More page. Now it is in three places, on one check and one download. Still
5.7.1+422, unreleased. Run: `bash .den/checks/check_update_place.sh` (long: it runs a patched copy of
check_update_progress.sh, which runs check_self_update.sh and check_favorites.sh, each with a
`bin/release --dry-run`).

## Pins

- **Source** (`git diff 4b71bad`): `version: 5.7.1+422`; `updateChecker.dart`, `updateDownload.dart`,
  `updateProgressBlock.dart`, `budget/android`, `server/`, `bin/`, `pubspec.yaml`, `pubspec.lock` unchanged.
  `SettingsPageContent` opens with `if (selfUpdateSupported) SettingsHeader(title: "App")` and
  `if (selfUpdateSupported) updateActionInSettings(context),`, above the Theme header. The About page has
  `if (selfUpdateSupported) updateActionInAbout(context),` within 8 lines after `text: getVersionString(),`
  and the download block (`updateProgressInSettings()`) in both of its layouts. The More tile keeps
  `title: "Check for updates"` and shows `description: updateCheck.status()`; its block line stays.
  `updates.dart` goes through `updateCheck.tap(` (manual) and `updateCheck.background()` (on start) and has
  no `bool _checking` of its own. `updateAction.dart` neither prints nor logs.
- **Dart** (`dart/update_place_test.dart`, >= 6 widget tests on `UpdateActionRow` / `UpdateActionButton`
  with a Completer as the check and a `FakeDownloader` whose snapshot is set by hand; the clock is
  `DateTime.now()` plus offsets): the row reads "Clarity 5.7.1 · Check for updates" and one tap runs one
  check, "Checking…" shows in both places; "no update" shows "Up to date · checked just now" in place, then
  "5 min ago", then "at HH:MM" / "on YYYY-MM-DD" computed from the clock; the About action runs the same
  check; taps during a check answer `busy` and run nothing (the start check too); a running download's
  `update-block` is inside the row, below the tile, and a tap answers `showDownload` with no check; with
  `supported: false` nothing shows, not even with a download running.
- **check_update_progress.sh** from a copy with exactly 3 lines changed: its `source` path, its
  "settingsPage.dart gains exactly one line" rule turned into "the block line is still there" (this task
  changes Settings by design), and the favorites copy it makes also excludes `aboutPage.dart` from "no
  screen changed". Everything else in it, check_self_update.sh included, runs as written.

## Choices

- **Header and place:** "App", the first header of Settings, above Theme, so it is the first thing on
  the page. One row: an update icon (a spinner while checking), "Clarity <version> · Check for updates",
  the status as its subtitle, the download's block right under it. Shown only when `selfUpdateSupported`.
- **Last checked:** in memory only (`UpdateCheckState` in `updateAction.dart`, one instance `updateCheck`
  in `updates.dart`). Not persisted: after a restart the silent start check fills it in again. The
  status says "Up to date" only when the last check answered with nothing newer; the checker returns null
  for an unreachable feed too and cannot tell the two apart (the snackbar still says "or the update feed is
  unreachable"). The text refreshes on any rebuild; there is no timer ticking it while the page sits open.
- **Times:** under a minute "just now", under an hour "N min ago", the same day "at HH:MM", else
  "on YYYY-MM-DD".
- **About page:** a "Check for updates" text button with its status under it, in the column under the
  version number, beside the app icon; the download's block under the whole app-information block (it
  needs the width), in both the narrow and the two-column layout.
- **More tile:** unchanged title and icon; its description now shows the same status.
- **One check:** a tap anywhere while a download is active opens the progress popup (as before); while a
  check runs it does nothing; the start check skips while either runs.

# clarity-purple-icon (2026-12-05): what `check_purple_icon.sh` pins

Brian: "change the app icon to the purple icon used in the about page." The launcher icon is now the
purple lightbulb (arrow, $) from `budget/assets/icon/icon.png`, as an adaptive icon. 5.7.1+423,
unreleased. Run: `bash .den/checks/check_purple_icon.sh` (builds a debug APK).

## Pins (`purple_icon.py`)

- **fg** `drawable-nodpi/ic_launcher_fg.png`: corners alpha <= 8; no sample (alpha > 32) outside the
  66/108 dp safe circle (radius 132 at 432 px); the centre opaque; at most 20% of its opaque pixels
  purple (the bulb is pale glass and navy line, so a baked-in background fails).
- **bg** `ic_launcher_bg.png`: alpha 255 everywhere, no pixel with every channel > 200, >= 90% of it
  hue 250-290 (saturation > 0.2).
- **mono** exists, with an opaque silhouette on transparency.
- `mipmap-anydpi-v26/ic_launcher{,_round}.xml` point background/foreground/monochrome at the three layers.
- Legacy `mipmap-{m,h,xh,xxh,xxx}dpi/ic_launcher{,_round}.png` are 48/72/96/144/192 px and >= 40% purple.
- The debug APK's `drawable/ic_launcher_{fg,bg,mono}` files equal the tree's bytes.

## Choices

- **Generator:** `budget/tool/make_launcher_icon.py` (rerun from `budget/`). The bulb is cut from the
  1024 px source by colour: every background pixel is purple (red > green) and every bulb pixel has
  green >= red; largest blob, holes filled, 110 px source border ignored (the rounded-square rim).
  The background is a least-squares fit (quadratic + three gaussian glows round the bulb) to the purple
  pixels, held constant past the fitted disc, so it is full bleed with no white corners.
- **mono** is the bulb's dark line work (outline, arrow, $, screw base), not a filled blob, so a themed
  icon still reads as the bulb with its arrow.
- `icon-adaptive-foreground.png` is not used (it is the whole square icon, white corners).

## Retired by this change

`check_app_icon.sh` / `app_icon.py` (the old sprout icon) were DELETED (2026-12-20, checks-tidy): purple-icon superseded them and `check_purple_icon.sh` replaces them; the manifest icon refs, no flutter_launcher_icons section, no `<inset>`, no stale foreground PNG moved into it. They used to FAIL
by design until then.

# store-core (`check_store_core.sh`)

The data half of the clarity-store that `docs/store-api.md` pins: `server/clarity_server/store.py`, plus
`clarity store seed` and the store's line in `clarity backup`. No HTTP routes; store-api adds them.
Run: `bash .den/checks/check_store_core.sh`. It needs store.py and the 15 named tests in
`server/tests/test_store.py`, then runs them, `server/bin/check` and `check_server_backup.py`.
Every database in it is made up from the v48 DDL.

## The file

`CLARITY_STORE_DB`, or `store.db` beside `CLARITY_DB`. It holds the v48 DDL from `money_fixtures.py`
(a schema-48 `sqlite_master.sql`), copied into `store.V48_DDL`, and `user_version 48`. Beside it are
`store_changes`, `store_conflicts` and `store_meta`. store_meta is key/value: `seeded_at`,
`sync:<device>` (ms), `changes_floor`, `schema_mismatch`. Rows are kept in drift's units (epoch
**seconds**, 0/1). The API's ms and booleans are made at the edge (`api_transaction` and friends).

## Where the merge departs from Cashew (`_syncData` + `processSyncLogs`)

Ported faithfully:
- Table order: wallets, categories, budgets, category limits, transactions, titles, scanner
  templates, objectives, then DeleteLogs.
- Selection: `dateTimeModified >= lastSynced` or NULL (DeleteLogs: `>=` only).
- Everything is applied oldest `dateTimeModified` first.
- A DeleteLog deletes only a row older than itself, except scanner templates, which go
  unconditionally. Type 8 (Unused) is ignored.

Choices:
1. **Newer wins, really.** Cashew does `update where older` and then `insertOrReplace` without any
   condition, so in Cashew the incoming row always wins. The store keeps the newer row. On a tie the
   incoming row wins, as Cashew's replace does. The losing version always goes to store_conflicts,
   in both directions (store's version lost, or the device's).
2. **Conflict = different content and a different last writer.** The pin says "a row someone else
   changed". The last writer is the newest `store_changes.by` for that row. A row nobody has changed
   since the seed counts as `seed`, and a phone overwriting `seed` or its own earlier version is not
   a conflict. A DeleteLog that removes a row someone else changed is recorded with `won: null`. A
   delete the store refuses (its row is newer) is not recorded: nothing is lost.
3. **DeleteLogs are kept.** Incoming DeleteLogs are copied into the store's `delete_logs`. In Cashew
   every device reads every other device's file. With the store as the hub, a phone only ever sees
   the store's snapshot, so the store must re-publish other devices' deletes.
4. NULL `dateTimeModified` sorts as 0. Cashew would throw on it (`a.transactionDateTime!`).
5. **Schema refusal.** A snapshot that is not schema 48 raises `SchemaMismatch` (503
   `schema_mismatch`) before any row is touched. It does set `store_meta.schema_mismatch`, so
   writes are refused until a schema-48 merge **from the same device** clears it.
6. `lastSynced` is compared at drift's resolution (seconds: `ms // 1000`). If no time is given,
   merge uses `sync:<device>`. After a merge, `sync:<device>` is `synced_ms` (default now).

## Writes

Each write follows the pin's rules (fields, refs, UUID v4 keys, idempotent add, 409
`stale`/`exists`/`in_use`), stamps `dateTimeModified` and writes `store_changes`. Choices:
- `max(now, seen + 1)` is stored in seconds, as `max(now_s, ceil((seen+1)/1000))`.
- An added transaction gets `period_length 1, reoccurrence 3` (what the app writes on ordinary rows),
  with `original_date_due = date_created`.
- When an edit changes `amount` and leaves `income` out, `income` follows the sign.
- A category's `order` is the end of its own list (the same `main_category_pk`).
- A category with subcategories cannot become one.
- A delete writes a DeleteLog (type 4 or 1) stamped now.
- restore writes `lost` back at `max(now, current + 1 s)`, and the current row becomes a new conflict.

## Reads

- **list:** `dateCreated` desc, then `transactionPk` **asc**. The cursor is base64 `[date_s, pk]`.
  `q` uses SQLite `lower()`, which folds ASCII only.
- **month:** paid rows in the month, every category, per currency. It does not reuse money.py,
  whose summary drops category 0 and loans; the pin says Cashew's home screen, i.e. paid rows.
  `byCategory` is grouped by `category_fk` (the main category).
- **changes_since:** has no wait (that is store-api's). `prune_changes` drops entries over 30 days
  old and remembers the floor, which gives 410.

## Publish, seed, backup

- `publish(store, out)` is `VACUUM INTO`, then drop the `store_*` tables and set user_version 48:
  the whole-DB file that `createSyncBackup` uploads. The test checks that its DDL equals the v48
  DDL, and that a second store merges it.
- `clarity store seed --from PATH | --newest-backup [--force]` prints JSON with only
  `counts`/`months`/`totals`. The source is copied to a temp dir before `ATTACH`, so nothing is ever
  written beside a stored backup. Seeding writes no `store_changes`.
- `clarity backup run` also takes `hourly/store-<UTC>.db` and `daily/store-<day>.db` (same retention,
  same rsync) **only when store.db exists**, so check_server_backup's "exactly one hourly snapshot"
  still holds. `verify` then also checks the newest remote store snapshot: fresh,
  `integrity_check`, schema 48.

## Not verified

- No real Clarity app has merged a published snapshot. The format is checked only against the DDL.
- `--newest-backup` is exercised only on its error path (no stored backups in the fake home).
- The real `tunnel-bear` rsync is not exercised; a local directory stands in for the remote.

# store-api (`check_store_api.sh`, 2026-12-11)

The HTTP half of the clarity-store: `server/clarity_server/store_api.py` mounts every route of
`docs/store-api.md` at `/api/v2/store/` (from `app.create_app`), and `store_schema.json` beside it is a
JSON Schema (draft 2020-12) of every answer shape; `x-routes` maps "METHOD path" to its `$defs` name.
Run: `bash .den/checks/check_store_api.sh` (about 30 s). It runs `check_store_api.py`, then
`server/bin/check`. Every row is made up; the check starts the real server with no store.db, seeds one
with `clarity store seed --from`, and pairs three devices: `den` (store,store-edit), `reader` (store),
`phone` (backup).

What it pins:
- Every route answers 2xx at least once, and every 2xx answer validates against its `$defs` entry.
  Every error validates against `error` (`errorWithCurrent` for 409 stale/exists, `errorInUse` for
  409 in_use). Every answer, errors and 404s included, has `Cache-Control: no-store`.
- Every route: no token -> 401 `unauthorized` (store_api maps app.py's no_token/bad_token/locked_out to
  the pin's one code), a backup-only token -> 403 `missing_scope`, store-only: GETs 200, POST/DELETE 403.
- Each of the pin's 15 (status, code) pairs is hit, and no other code appears.
- `changes?wait=20` is still waiting after 0.5 s and answers within 1 s of an edit, with the edit's
  `by` (X-Clarity-Actor). 16 waiters sleep; the 17th answers at once (as wait=0); one edit wakes all
  16. store_api.py may not contain `time.sleep`/`asyncio.sleep` (no polling).
- A 65 KiB body is 413 `too_large` on add and edit.

Choices (where the pin is silent):
- A bad `X-Clarity-Actor` is 400 `bad_field`, on every route. Without it, `by` is the device's name.
- `since` and `wait` are optional (default 0). A missing or non-integer `seen` on DELETE is `bad_query`.
- Malformed `month/{YYYY-MM}` is 400 `bad_query` (store.py's), not `bad_id`. A conflict id must match the
  path-id rule (`bad_id`), then a non-number or unknown id is 404.
- Every route but `health` is 503 `store_not_seeded` until seeded. `health` answers
  `{ok: false, seq: 0, seededAt: null, ...}` then, and the server never creates store.db by itself
  (so `clarity backup` keeps skipping the store until a seed).
- An idempotent add (200) does not wake waiters; only a real write does.
- Only writes through this server's HTTP wake a waiter. A write from another process (a CLI merge) is
  seen by the next call, or when the wait ends.
- `currency` is `string|null` in the schema: null only for a wallet with no currency.

Not verified: den's own group (`/api/v1/clarity/*`, 502 `clarity_auth`, `clarity_down`) is den-fleet's.

# sync-server (`check_sync_server.sh`, 2026-12-11)

Cashew's own sync against the clarity-store: `server/clarity_server/sync_api.py` mounts `/api/v2/sync/` (device
scope `sync`, from `app.create_app`). Not in docs/store-api.md (unchanged) and not in den's group.
Run: `bash .den/checks/check_sync_server.sh` (about 45 s). It runs `check_sync_server.py`, then
`check_store_api.sh` (which runs `server/bin/check`). Every row is made up.

Routes (shaped for SyncBackend listFiles / uploadFile / downloadFile):
- `POST upload?name=sync-<clientID>.sqlite`, raw SQLite body of at most 64 MiB (declared or streamed: 413
  `too_large`). It is merged with `store.merge` as the paired device (`by` = its name, sanitised to
  `[A-Za-z0-9._-]{1,64}`; `sync:<device>` keeps the last-synced time), and only then kept as that device's
  latest file. Answer `{id, name, modified (ms, server clock), bytes, merged: {table: n, deleted?: n}, conflicts}`.
  Not schema 48: 409 `schema_mismatch`, nothing merges and the device's previous file stays (merge still sets
  `store_meta.schema_mismatch`, so store-API writes are 503 until a schema-48 upload from that device). Not
  SQLite: 400 `not_sqlite`. A name that is not `sync-<1-200 chars without / \\ or controls>.sqlite`, or is
  `sync-store.sqlite`: 400 `bad_query`.
- `GET files`: **only the store's snapshot**: `[{id: "store", name: "sync-store.sqlite", modified, bytes}]`.
  `modified` = the store's last change (newest `store_changes.ts`, else `seeded_at`), in ms; it does not move
  without a change. `bytes` is the last published snapshot's size (the store file's before the first publish).
- `GET file/{id}`: `store` re-publishes (`store.publish` to `$CLARITY_DATA/sync/store.sqlite`) when the store
  changed since the last publish, then sends it. A device file id (`d-<16 hex>`, sha256 of the device name)
  returns that device's latest upload. Unknown id: 404.
- Every route is 503 `store_not_seeded` before a seed. Files live in `$CLARITY_DATA/sync/`, their rows in the
  store's `store_sync_files` (dropped from the published snapshot with the other `store_*` tables).
- `clarity device grant NAME SCOPE...` / `ungrant NAME SCOPE...` change a live device's scopes in place
  (no re-pair, next request). An unknown scope or an unknown device: exit 1.

Why other phones' files are not listed: the store is the hub. It holds every device's rows and re-publishes
their DeleteLogs (store-core choice 3), so the snapshot carries everything. A phone that also took another
phone's file would apply it with Cashew's incoming-always-wins rule and could undo the store's newer-wins result.
Known gap with two or more phones: phone B filters the store's rows by `dateTimeModified >= lastSynced(store)`,
so a row phone A edited offline and uploaded later, stamped before a store change B already pulled, reaches B
only when it is next edited. With one phone (today) this cannot happen.

store.py change: merge no longer re-adds a row that the store holds a newer DeleteLog for (a phone that has
not yet downloaded a delete uploads its stale copy first, because `_syncData` uploads before it downloads).

What it pins: scope + grant/ungrant (403 before, 200 after, no re-pair); A uploads a new row and a DeleteLog,
the store merges both; B lists exactly `sync-store.sqlite`, downloads it (schema 48, no `store_*` tables) and
sees A's row and delete; an edit and a delete through `/api/v2/store` reach the next snapshot, stamped new
enough for Cashew's filter (the delete as a type-4 DeleteLog); `modified` moves only on change; B's upload
records two newer-wins conflicts (B newer wins, den newer wins) and does not resurrect deleted rows; a schema-47
upload is 409 with nothing merged; bad names, non-SQLite, unknown id; 64 MiB + 1 declared and streamed are 413.

For the app task (phone side):
- `uploadFile(name, bytes)` -> `POST upload?name=<name>`; `listFiles()` -> `GET files`; `downloadFile(id)` ->
  `GET file/<id>`; `modifiedTime` = `DateTime.fromMillisecondsSinceEpoch(modified)`.
- `createSyncBackup` calls `deleteFile` on any listed file named like its own; none is listed, but
  `deleteFile` should be a quiet no-op for `sync-*` names (deleteBackup shows a snackbar on a throw).
- `createBackup(deleteOldBackups: true)` also runs `deleteRecentBackups` over `listFiles`; the sync backend
  must not hand it the store snapshot to delete. The old backup upload (`/api/v1/backups`) is separate.
- Cashew keys lastSynced by `getDeviceFromSyncBackupFileName`: for `sync-store.sqlite` that is `store.sqlite`.
- A 409 `schema_mismatch` means the phone runs another schema: say so, do not retry in a loop.

Not verified: no real Clarity app has run this flow; Cashew's merge of the snapshot is checked only by reading
the downloaded file, not by running `_syncData`.

# phone-sync (`check_phone_sync.sh`, 2026-12-11)

Clarity's built-in Cashew sync (`budget/lib/struct/syncClient.dart`) against `/api/v2/sync/` (sync-server above).
Run: `bash .den/checks/check_phone_sync.sh` (a few minutes: two `flutter test` runs and a release build).
Every row and token is invented; both servers listen on loopback only.

What it pins:
- `phone_sync_routing_test.dart` (fake server, 10 tests): `uploadFile("sync-*.sqlite")` -> `POST /api/v2/sync/upload?name=`,
  any other name -> `POST /api/v1/backups`; `listFiles(nameContains: "sync-")` lists only `GET /api/v2/sync/files`;
  `listFiles()` lists only the backups while the switch is off, backups + sync files while it is on;
  `downloadFile("store" | "d-<16 hex>")` -> `/api/v2/sync/file/<id>`, any other id -> `/api/v1/backups/<id>`;
  `deleteFile` of a sync id is a quiet no-op. The switch is off on a new install and on upgrade (old settings with
  `backupSync: true`, paired); turning it on sets `backupSync` and `hasSignedIn`. A 403 or a 409 `schema_mismatch`
  turns it off and shows one message (without the token); a 500 or a dead server leaves it on.
- `phone_sync_e2e_test.dart` (5 tests) with `phone_sync_server.py`: the real clarity-server, a store seeded from an
  invented schema-48 file, devices `phone-a`, `phone-b` (backup + sync) and `den` (store, store-edit). Two app
  databases (copies of the seed) sync with the app's own code: `ClaritySyncBackend` uploads
  `sync-<clientID>.sqlite`, then `_syncData`'s pull loop (lastSynced check, `downloadFile`, `collectSyncLogs`,
  `processSyncLogs`). A row added on A reaches B; an edit through `/api/v2/store` reaches A; a delete on A
  (`deleteTransaction`, a DeleteLog) reaches B; a delete through `/api/v2/store` reaches both.
- `bin/release --dry-run --out ~/.local/share/clarity/phone-sync-release` (override: `PHONE_SYNC_APK_DIR`) builds
  `clarity-5.8.0.apk`, which bundles `lib/arm64-v8a/libsqlite3.so` and has versionName 5.8.0. Never published.

Choices:
- The switch ("Sync with red", in the Backups sheet) is the shared preference `claritySyncWithRed`, beside the
  pairing and outside `userSettings`, so a restored backup or an upgrade never turns it on. `_syncData` and
  `createSyncBackup` return at once on red unless it is on and the phone is paired; Cashew's own `backupSync`
  (default true, so on for every existing install) is no longer enough. Before this change, a paired phone's
  startup `_syncData` uploaded `sync-<clientID>.sqlite` to `/api/v1/backups` as one more backup; now nothing.
- Triggers (`lib/struct/claritySync.dart`): 5 s after app start (with the auto backup), resume, 5 s after the last
  local edit (`watchAllForAutoSync`, debounced, ignored while a sync runs) and every 15 min while in the foreground.
  `runAllCloudFunctions` on app load also runs `syncData`, as in Cashew; `canSyncData` keeps them from overlapping.
- On red `createSyncBackup` uploads directly (no `deleteBackup`, no `createBackup`), so a failure reaches the
  caller instead of createBackup's snackbar: offline is skipped quietly (one `print` of the error text), a refusal
  turns the switch off. Refusals are caught in `ClaritySyncBackend` itself, so every path (startup
  `runAllCloudFunctions`, pull to refresh, the triggers) turns the switch off.
- Logging: `_syncData` printed every pulled row (`print(newTransactions)`) and `processSyncLogs` printed each row's
  name. Both now print only types and counts. `collectSyncLogs` is `_syncData`'s collection step, moved out
  unchanged so the e2e test runs the same code.

Not verified: no real phone has run it. The e2e test drives the backend and `_syncData`'s pull/merge path,
not `_syncData` itself (it needs a BuildContext, path_provider and the loading widgets); the switch UI, the
timers and the lifecycle triggers are not exercised by any test.

# backup-verify (`check_backup_verify.sh`, 2026-12-12)

Files: `check_backup_verify.sh` (runs the scenarios, then the protected `check_server_backup.py`, which runs
`server/bin/check`), `check_backup_verify.py` (the scenarios), `fake_rsync/rsync` (put first on PATH: logs
each call to `$FAKE_RSYNC_LOG`, then runs the real rsync, except that while `$FAKE_RSYNC_STATE` holds a count
above 0, a call containing `$FAKE_RSYNC_MATCH` exits 255 instead. A dropped `--files-from` fetch copies the
first half of its list before it exits). The remote is a temp folder. Nothing touches tunnel-bear. About 15 s
plus the server-backup check.

## Pins
- After a first verify (6 backups fetched, `fetched_backups=6`), a second verify prints `fetched_backups=0`,
  makes no `--files-from` call and lists `backups/` exactly once. A new backup gives `fetched_backups=1`.
- `backup run` with 2 dropped calls, verify with 2 dropped listings, and `verify --full` with a fetch cut off
  halfway all exit 0. The retry of the cut-off fetch completes it, and all 7 backups count as fetched.
- A drop that persists (fetch, listing, push) exits non-zero and says `link to tunnel-bear dropped`. The
  verify messages never say `missing` or `off-box copy wrong or missing`. This also holds with no ledger,
  which is the 2026-12-12 10:50 case.
- A verified file removed from the remote, with a dropped listing first, fails with
  `off-box copy wrong or missing` and `<sha>.sqlite missing`. A verified file rewritten at a different size
  fails with `does not hash`. The size changed, so it is fetched again. A file that failed its hash leaves
  the ledger and is fetched on the next run.
- A same-size corruption of a verified file passes the hourly verify (`fetched_backups=0`, by design) and
  fails `verify --full`. On a good remote, `--full` prints `full_rehash=forced fetched_backups=7` and
  records `full_at`. With `full_at` set 8 days back, the next plain verify prints `full_rehash=weekly` and
  fetches all 7. The verify after that fetches 0.
- Across every verify above, the remote tree (names, sizes, mtimes) is unchanged.

## Choices
- Ledger: `$CLARITY_BACKUP_DIR/verify-ledger.json`, keyed by the remote string:
  `{remote: {"full_at": ts, "verified": {sha: {"size", "at"}}}}`. It sits outside `hourly/` and `daily/`,
  so it is never pushed. Keying by remote means a different remote, such as the protected check's broken
  copies, starts with no ledger and gets a full fetch.
- Full re-hash: on `--full`, or when `full_at` is 7 days old. `full_at` moves only when a full run finds
  nothing wrong. A full run that the link cuts off is tried again the next hour.
- Retries: `CLARITY_BACKUP_RETRIES` (default 3) after the first try. The backoff before retry i is
  `CLARITY_BACKUP_BACKOFF` (default 5 s) times i, so 5, 10 and 15 s. Only rc 255, 12, 30 and 35 are
  retried. Anything else, such as rc 23 on a listing of a directory that does not exist, is reported at
  once as `off-box copy wrong or missing`. A hash mismatch, or a name absent from a listing that
  succeeded, is never retried.
- A retried fetch reuses its temp folder, so rsync skips the files the dropped attempt already got.

# release-build (`check_release_build.sh`, 2026-12-19)

Run: `nohup bash .den/checks/check_release_build.sh > ~/.local/share/clarity/release-build-check.run.log 2>&1 &`
(ONE clean `bin/release --dry-run`, ~5-15 min). bin/release's own log is kept at
`~/.local/share/clarity/release-build-check.log` and the APK in `~/.local/share/clarity/release-build-check-out/`
(both overwritten each run), so a killed session never loses the evidence.

- **Root cause of the failed 5.8.0 publish (two parts):**
  1. pub treats each hosted URL as a different source. The lock names `https://pub.flutter-io.cn`; red's normal env
     has no `PUB_HOSTED_URL`, so pub (pub.dev) re-resolved all 211 packages (`/tmp/clarity-release.log`:
     `Changed 211 dependencies!`, local_auth 3.0.4 / local_auth_android 2.4.0). den's env sets the cn host, which is
     why the 2026-12-11 worker dry run built.
  2. The compile failures were stale Gradle/Kotlin state in the main checkout's `budget/build`, not the lock.
     `/tmp/clarity-release2.log` (cn host, committed lock): `e: .../local_auth_android-2.2.0/.../LocalAuthPlugin.kt:36:27
     Unresolved reference 'AuthenticationHelper'`, yet `AuthenticationHelper.kt` sits in the same package of that
     same 2.2.0 source tree. Kotlin compiled against incremental caches from another source tree: the main
     checkout's `budget/build/local_auth_android/intermediates/source_set_path_map/release/mapReleaseSourceSetPaths/file-map.txt`
     still points at `local_auth_android-2.4.0/android/src/main/res`, left by attempt 1 two minutes earlier.
     Proved by this check: from a clean `budget/build`, the committed lock (local_auth_android 2.2.0) builds a
     release APK with Flutter 3.47.5 and the current AGP 8.11.1 / Kotlin 2.2.20.
- **bin/release now:** pins `PUB_HOSTED_URL=https://pub.flutter-io.cn` (the one pub host; red reaches it, and the
  committed lock names it) plus `FLUTTER_STORAGE_BASE_URL=https://storage.flutter-io.cn`, deletes `budget/build`, runs
  `flutter pub get --enforce-lockfile` and stops with `LOCK_WOULD_CHANGE` if the lock would change (after pub get and
  after the build). Moving to another host means re-locking deliberately and changing that one line.
- **Check:** cheap source checks (exactly one `export PUB_HOSTED_URL=` in bin/release, `pub get --enforce-lockfile`,
  `LOCK_WOULD_CHANGE`, and every hosted url in the lock is that host); then a lock rewritten to name pub.dev must stop
  bin/release with `LOCK_WOULD_CHANGE` before Gradle runs; then one dry run with `PUB_HOSTED_URL` and
  `FLUTTER_STORAGE_BASE_URL` unset: `pubspec.lock` byte-identical, `lib/<abi>/libsqlite3.so` for every ABI with
  libflutter.so (arm64-v8a required), aapt2 versionName/versionCode = pubspec's. Does not source flutter_common.sh
  (it exports PUB_HOSTED_URL). Fails on main before this change (no `--enforce-lockfile` in bin/release).
- **Load flake:** an earlier run's build died after 11 min with `:app_links:verifyReleaseResources ... AAPT2 ...
  Link timed out` (red under load). The check caps Gradle at `-Dorg.gradle.workers.max=8`; it no longer retries.
  The likely cause, measured 2026-12-19 07:58: builds run in the `heavy-clarity-*.scope` cgroup (memory.high
  10 GB), where the still-alive Gradle daemon (6.7 GB RSS) and an idle KotlinCompileDaemon from an earlier
  run (2.4 GB) left the Dart compilers (frontend_server, gen_kernel) thrashing: ~820 MB/s of disk reads,
  `memory.events high 31123959`, no progress for 20+ min. Killing only the idle KotlinCompileDaemon (Kotlin
  respawns it on demand; the Gradle daemon was left alone, never `--stop`) dropped reads to ~1 MB/s, and the
  build finished minutes later. If a build here stalls, check that cgroup's `memory.current` first.
- **Stale daemon, fixed in bin/release (release-build-2, 2026-12-19 08:15):** the acceptance run of the first
  version of this check failed `:app:convertShrunkResourcesToBinaryRelease` with `AAPT2 ... Daemon #7: Daemon
  startup failed` after eight `AAPT2 ... Failed to shut down within 30 seconds`. Cause, measured: the Gradle daemon
  (pid 1152703, 8.4 GB RSS) and its KotlinCompileDaemon outlived the-den's 05:51 `bin/release` and stayed in
  `heavy-clarity-1151397.scope`, at memory.current 10 996 477 952 over memory.high 10 737 418 240, so every later
  build that reused that daemon ran permanently throttled. bin/release now exports
  `GRADLE_OPTS=... -Dorg.gradle.daemon=false -Dorg.gradle.project.kotlin.compiler.execution.strategy=in-process`:
  each release gets a fresh single-use Gradle JVM (with Kotlin inside it) in the caller's own cgroup, and the
  check fails if that line goes. Nobody killed the old daemon; it is harmless once nothing connects to it.
- No dependency or app change, so the version stays 5.8.0+424. stash@{0} (a pub.dev lock, local_auth_android 2.3.0,
  209 url lines moved to pub.dev) was NOT the lock that built on 2026-12-11; that build used the committed cn lock.
  The stash is left for the managing agent. Before publishing from the main checkout, `bin/release` itself now
  clears its stale `budget/build`.

# checks-tidy (`check_checks_tidy.sh`)

2026-12-20. Old checks pinned facts that later, deliberate changes moved. Version lines are now
`version_at_least NAME+CODE` (flutter_common.sh): version name (sort -V) and build number must both be >= the
pinned ones. `check_app_icon.sh` / `app_icon.py` were deleted (purple-icon superseded them); their still-true
assertions live in `check_purple_icon.sh`. `__pycache__/` is gitignored.
Run: `bash .den/checks/check_checks_tidy.sh` (source-only, no builds).

# clarity-sync-switch-reach (`check_sync_switch_reach.sh`, 2026-12-26)

Brian: "there is no option under backups." The "Sync with red" switch (key `claritySyncWithRed`) only lived in
BackupManagement (the managing backups sheet), reachable only from AccountsPage, which nothing opened since 8bd1e25.
Now `ClaritySyncSwitch` (accountAndBackup.dart) is the one switch, used by BackupManagement and by
`SettingsBackupsSection`, which Settings renders under the "Backups" header: Export, Import, then "Sync with red",
then "Backups on red" (opens `chooseBackup(context, isManaging: true)`: automatic backups, restore). Both rows are
hidden unless syncBackend is ClaritySyncBackend. Unpaired: the switch shows disabled with "Pair with red first"
and a tap opens ClarityPairPage. Behaviour unchanged: off by default, turnOnClaritySync / setClaritySyncEnabled.
Version 5.8.1+425. Not published. check_phone_sync.sh still pins exactly 5.8.0 (protected): it fails on 5.8.1 by
design of that pin; this check runs its Dart tests (routing + e2e) without the APK build.
Run: `bash .den/checks/check_sync_switch_reach.sh`.
