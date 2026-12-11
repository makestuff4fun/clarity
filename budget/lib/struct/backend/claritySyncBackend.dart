import 'dart:typed_data';

import 'package:budget/database/tables.dart';
import 'package:budget/struct/backend/clarityServer.dart';
import 'package:budget/struct/backend/syncBackend.dart';
import 'package:budget/struct/databaseGlobal.dart';
import 'package:budget/struct/settings.dart';
import 'package:crypto/crypto.dart' as crypto;
import 'package:flutter/foundation.dart';

// Pairing state lives in the app's private shared preferences, outside
// "userSettings", so it never ends up in the database or a backup.
const String _kToken = "clarityServerToken";
const String _kBaseUrl = "clarityServerUrl";
const String _kLastSha = "clarityLastUploadSha256";
const String _kLastAttempt = "clarityLastAutoBackupAttempt";
const String _kLastSettings = "clarityLastUploadSettings";

const Duration kClarityAutoBackupInterval = Duration(minutes: 15);

String? clarityToken() => sharedPreferences.getString(_kToken);

String clarityBaseUrl() =>
    sharedPreferences.getString(_kBaseUrl) ?? ClarityServer.kServerUrl;

bool get clarityPaired => (clarityToken() ?? "").isNotEmpty;

/// Stores the token issued by red for this device.
Future<void> storeClarityPairing(String token, String baseUrl) async {
  await sharedPreferences.setString(_kToken, token);
  await sharedPreferences.setString(_kBaseUrl, baseUrl);
  await sharedPreferences.remove(_kLastSha);
  await sharedPreferences.remove(_kLastAttempt);
}

String _sha256(Uint8List bytes) => crypto.sha256.convert(bytes).toString();

/// Backups on clarity-server on red. Each upload is one backup; red keeps
/// every one of them (and mirrors them to tunnel-bear), so nothing is deleted.
class ClaritySyncBackend implements SyncBackend {
  ClaritySyncBackend();

  ClarityServer get server => ClarityServer(
        baseUrl: clarityBaseUrl(),
        token: clarityToken,
      );

  SyncAccount _account() {
    final String host = Uri.parse(server.baseUrl).host;
    return SyncAccount(id: host, email: host, displayName: "Clarity on red");
  }

  @override
  SyncAccount? get currentAccount => clarityPaired ? _account() : null;

  /// "Signed in" means paired: there is a token from a clarity://provision link.
  @override
  Future<SyncAccount?> signIn({bool silent = false}) async {
    if (clarityPaired) return _account();
    if (silent) return null;
    throw "Not paired with red yet: open the clarity://provision link";
  }

  /// The token is kept: unpairing happens on red (clarity device revoke).
  @override
  Future<void> signOut() async {}

  /// Runs a call to /api/v2/sync; a refusal from red turns "Sync with red" off.
  Future<T> _sync<T>(Future<T> Function() call) async {
    try {
      return await call();
    } on ClarityServerException catch (e) {
      if (isClaritySyncRefusal(e)) await claritySyncRefused(e);
      rethrow;
    }
  }

  /// Listing: the backups exactly as before, plus red's sync file when "Sync with red" is on.
  /// A [nameContains] naming the sync files ("sync-") lists only /api/v2/sync.
  @override
  Future<List<SyncFile>> listFiles({String? nameContains}) async {
    final bool onlySync =
        nameContains != null && isClaritySyncFileName(nameContains);
    final List<SyncFile> files = [
      if (!onlySync) ...await _listBackups(),
      if (onlySync || claritySyncEnabled) ...await listSyncFiles(),
    ];
    if (nameContains == null) return files;
    return files.where((f) => f.name!.contains(nameContains)).toList();
  }

  /// Cashew's sync files on red: only the store's snapshot, "sync-store.sqlite".
  Future<List<SyncFile>> listSyncFiles() => _sync(() async => [
        for (final ClaritySyncFile f in await server.syncList())
          SyncFile(
            id: f.id,
            name: f.name,
            modifiedTime: DateTime.fromMillisecondsSinceEpoch(f.modified),
            size: f.bytes,
          )
      ]);

  Future<List<SyncFile>> _listBackups() async {
    final List<SyncFile> files = [
      for (final ClarityBackup b in await server.list())
        SyncFile(
          id: b.id,
          name: "${b.device}-${b.sha256.substring(0, 8)}.sqlite",
          modifiedTime:
              DateTime.fromMillisecondsSinceEpoch((b.ts * 1000).round()),
          size: b.bytes,
        )
    ];
    return files;
  }

  /// "sync-*.sqlite" goes to /api/v2/sync (red merges it into the store); anything else is a
  /// backup on /api/v1/backups, as before.
  @override
  Future<SyncFile> uploadFile({
    required String name,
    required Uint8List bytes,
    String? description,
    bool appData = true,
  }) async {
    if (isClaritySyncFileName(name)) {
      final ClaritySyncFile f = await _sync(() => server.syncUpload(name, bytes));
      return SyncFile(
        id: f.id,
        name: f.name,
        modifiedTime: DateTime.fromMillisecondsSinceEpoch(f.modified),
        size: f.bytes,
      );
    }
    final ClarityBackup b = await server.upload(bytes);
    await sharedPreferences.setString(_kLastSha, b.sha256);
    return SyncFile(
      id: b.id,
      name: name,
      modifiedTime: DateTime.fromMillisecondsSinceEpoch((b.ts * 1000).round()),
      size: b.bytes,
    );
  }

  @override
  Future<Uint8List> downloadFile(String fileId) => isClaritySyncFileId(fileId)
      ? _sync(() => server.syncDownload(fileId))
      : server.download(fileId);

  /// Red replaces a device's sync file on each upload, so deleting one is a quiet no-op.
  @override
  Future<void> deleteFile(String fileId) async {
    if (isClaritySyncFileId(fileId)) return;
    throw "Deleting backups is not supported: red keeps every backup";
  }
}

// --- "Sync with red": Cashew's own sync against the clarity-store (/api/v2/sync/) ---

/// Kept beside the pairing, outside "userSettings", so restoring a backup never turns it on.
const String _kSyncOn = "claritySyncWithRed";

/// Cashew's sync file names: "sync-<clientID>.sqlite" (and red's "sync-store.sqlite").
bool isClaritySyncFileName(String name) => name.startsWith("sync-");

/// Ids of /api/v2/sync files: "store", or "d-<16 hex>" for a device's own upload.
bool isClaritySyncFileId(String id) =>
    id == "store" || RegExp(r"^d-[0-9a-f]{16}$").hasMatch(id);

/// The "Sync with red" switch. Off unless the user turned it on on this phone.
bool get claritySyncEnabled => sharedPreferences.getBool(_kSyncOn) ?? false;

/// Sync runs only with the switch on, the phone paired and red as the backend.
bool get claritySyncActive =>
    !kIsWeb &&
    claritySyncEnabled &&
    clarityPaired &&
    syncBackend is ClaritySyncBackend;

/// Turns "Sync with red" on or off, with the settings Cashew's _syncData checks.
Future<void> setClaritySyncEnabled(bool on) async {
  await sharedPreferences.setBool(_kSyncOn, on);
  await updateSettings("backupSync", on,
      pagesNeedingRefresh: [], updateGlobalState: false);
  if (on && clarityPaired) {
    await updateSettings("hasSignedIn", true,
        pagesNeedingRefresh: [], updateGlobalState: false);
  }
}

/// A refusal from red: the token lacks `sync` (403) or the database is another schema (409).
bool isClaritySyncRefusal(Object e) =>
    e is ClarityServerException &&
    (e.status == 403 || (e.status == 409 && e.code == "schema_mismatch"));

/// The one message shown when red refuses; the app sets it to a snackbar.
void Function(String message)? onClaritySyncRefused;

String claritySyncRefusalMessage(ClarityServerException e) => e.status == 403
    ? "Sync with red is off: red has not allowed this phone to sync yet."
    : "Sync with red is off: red keeps a different database version than this app.";

/// Turns the switch off and says why, once.
Future<void> claritySyncRefused(ClarityServerException e) async {
  final bool wasOn = claritySyncEnabled;
  await setClaritySyncEnabled(false);
  print("Sync with red turned off: refused with HTTP ${e.status}");
  if (wasOn) onClaritySyncRefused?.call(claritySyncRefusalMessage(e));
}

bool _autoBackupRunning = false;

/// Uploads the database to red when it changed since the last successful
/// upload. Runs on app open and resume, at most every
/// [kClarityAutoBackupInterval]; fails silently (offline, revoked, ...).
Future<void> clarityAutoBackup({bool force = false}) async {
  if (kIsWeb || _autoBackupRunning) return;
  if (syncBackend is! ClaritySyncBackend || !clarityPaired) return;
  if (appStateSettings["autoBackups"] != true) return;
  final int now = DateTime.now().millisecondsSinceEpoch;
  final int last = sharedPreferences.getInt(_kLastAttempt) ?? 0;
  if (!force && now - last < kClarityAutoBackupInterval.inMilliseconds) return;
  _autoBackupRunning = true;
  try {
    await sharedPreferences.setInt(_kLastAttempt, now);
    // Settings travel inside the database; only rewrite them when they
    // changed, otherwise the new timestamp alone would make every check
    // look like a change.
    final String settings = sharedPreferences.getString("userSettings") ?? "";
    if (settings != "" &&
        settings != sharedPreferences.getString(_kLastSettings)) {
      await backupSettings();
    }
    final Uint8List bytes = (await getCurrentDBFileInfo()).dbFileBytes;
    final String sha = await compute(_sha256, bytes);
    if (sha == sharedPreferences.getString(_kLastSha)) return;
    await (syncBackend as ClaritySyncBackend).server.upload(bytes);
    await sharedPreferences.setString(_kLastSha, sha);
    await sharedPreferences.setString(_kLastSettings, settings);
    await updateSettings("lastBackup", DateTime.now().toString(),
        pagesNeedingRefresh: [], updateGlobalState: false);
  } catch (e) {
    print("Automatic backup to red skipped: " + e.toString());
  } finally {
    _autoBackupRunning = false;
  }
}
