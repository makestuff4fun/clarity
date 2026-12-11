// Acceptance: clarity/phone-sync, end to end. Copied into budget/test/den_accept/ by
// check_phone_sync.sh, which starts a real clarity-server with a fake seeded store
// (phone_sync_server.py) and passes it in CLARITY_PHONE_SYNC (a JSON file).
//
// Two app databases stand in for two phones. Each syncs with the app's own code:
// ClaritySyncBackend uploads "sync-<clientID>.sqlite" (what createSyncBackup sends), then the
// pull is _syncData's loop: listFiles, the lastSynced check, downloadFile, collectSyncLogs
// (the SyncLogs _syncData builds) and processSyncLogs on the phone's database. Only the
// BuildContext-bound parts of _syncData (popups, progress bar, path_provider) are left out.
// Plain test(), never testWidgets: flutter_test's widget binding fakes every HttpClient.
import 'dart:convert';
import 'dart:io';
import 'dart:typed_data';

import 'package:budget/database/tables.dart';
import 'package:budget/struct/backend/claritySyncBackend.dart';
import 'package:budget/struct/backend/syncBackend.dart';
import 'package:budget/struct/databaseGlobal.dart';
import 'package:budget/struct/settings.dart';
import 'package:budget/struct/syncClient.dart';
import 'package:drift/native.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

class Phone {
  final String name, token, client;
  final File file;
  final FinanceDatabase db;
  String lastSyncedPrefs = '{}';
  Phone(this.name, this.token, this.client, this.file)
      : db = FinanceDatabase(NativeDatabase(file, logStatements: false));
}

late Map<String, dynamic> cfg;
late Directory tmp;
late Phone a, b;
final backend = ClaritySyncBackend();

/// Make [p] the running app: its token, clientID, database and its own lastSynced map.
Future<void> use(Phone p) async {
  await storeClarityPairing(p.token, cfg['base']);
  await sharedPreferences.setString('dateOfLastSyncedWithClient', p.lastSyncedPrefs);
  clientID = p.client;
  database = p.db;
}

Future<void> leave(Phone p) async {
  p.lastSyncedPrefs = sharedPreferences.getString('dateOfLastSyncedWithClient') ?? '{}';
}

/// One sync of [p]: upload, then pull, as _syncData does.
Future<int> sync(Phone p) async {
  await use(p);
  await p.db.customStatement('PRAGMA wal_checkpoint(TRUNCATE)');
  final Uint8List bytes = await p.file.readAsBytes();
  await syncBackend.uploadFile(name: getCurrentDeviceSyncBackupFileName(), bytes: bytes);

  final List<SyncLog> logs = [];
  final List<SyncFile> pulled = [];
  for (final SyncFile f in await syncBackend.listFiles()) {
    if (!isSyncBackupFile(f.name) || isCurrentDeviceSyncBackupFile(f.name)) continue;
    final DateTime lastSynced = await getDateOfLastSyncedWithClient(getDeviceFromSyncBackupFileName(f.name));
    if (f.modifiedTime == null || !f.modifiedTime!.toLocal().isAfter(lastSynced)) continue;
    final List<int> data = await syncBackend.downloadFile(f.id!);
    final File sf = File('${tmp.path}/${p.name}-syncdb.sqlite');
    await sf.writeAsBytes(data, flush: true);
    final FinanceDatabase syncDb = FinanceDatabase(NativeDatabase(sf, logStatements: false));
    try {
      logs.addAll(await collectSyncLogs(syncDb, lastSynced));
    } finally {
      await syncDb.close();
    }
    pulled.add(f);
  }
  await p.db.processSyncLogs(logs);
  for (final SyncFile f in pulled) {
    await setDateOfLastSyncedWithClient(
        getDeviceFromSyncBackupFileName(f.name), f.modifiedTime?.toLocal() ?? DateTime(0));
  }
  await leave(p);
  return pulled.length;
}

Future<dynamic> store(String method, String path, {Map<String, dynamic>? body}) async {
  final c = HttpClient();
  try {
    final req = await c.openUrl(method, Uri.parse('${cfg['base']}/api/v2/store/$path'));
    req.headers.set('authorization', 'Bearer ${cfg['tokenDen']}');
    if (body != null) {
      req.headers.contentType = ContentType.json;
      req.write(jsonEncode(body));
    }
    final res = await req.close();
    final text = await utf8.decodeStream(res);
    expect(res.statusCode, inInclusiveRange(200, 201), reason: '$method $path: ${res.statusCode} $text');
    return jsonDecode(text);
  } finally {
    c.close(force: true);
  }
}

Future<Transaction?> txn(Phone p, String pk) => p.db.tryGetTransactionFromPk(pk);

Future<void> tick() => Future.delayed(const Duration(milliseconds: 1100));

void main() {
  setUpAll(() async {
    final path = Platform.environment['CLARITY_PHONE_SYNC'];
    if (path == null) fail('CLARITY_PHONE_SYNC is not set: run .den/checks/check_phone_sync.sh');
    cfg = jsonDecode(File(path).readAsStringSync()) as Map<String, dynamic>;
    tmp = Directory.systemTemp.createTempSync('clarity-phone-sync-');
    final seed = File(cfg['seed']);
    SharedPreferences.setMockInitialValues({});
    sharedPreferences = await SharedPreferences.getInstance();
    appStateSettings = {'backupSync': true, 'hasSignedIn': true, 'sharedBudgets': false};
    configureBackends(sync: backend);
    a = Phone('a', cfg['tokenA'], 'phone_a-1765400000000', seed.copySync('${tmp.path}/a.sqlite'));
    b = Phone('b', cfg['tokenB'], 'phone_b-1765400000001', seed.copySync('${tmp.path}/b.sqlite'));
    await setClaritySyncEnabled(true);
    // First sync of each phone: both start from the same records as the store.
    expect(await sync(a), 1, reason: 'phone A must pull sync-store.sqlite');
    expect(await sync(b), 1, reason: 'phone B must pull sync-store.sqlite');
  });
  tearDownAll(() async {
    await a.db.close();
    await b.db.close();
    tmp.deleteSync(recursive: true);
  });

  test('only red lists a sync file, and only the store snapshot', () async {
    await use(a);
    final files = await syncBackend.listFiles(nameContains: 'sync-');
    expect(files.map((f) => f.name), ['sync-store.sqlite']);
    expect(getDeviceFromSyncBackupFileName(files.single.name), 'store.sqlite');
  });

  test('a row added on phone A appears on phone B', () async {
    await tick();
    final now = DateTime.now().millisecondsSinceEpoch ~/ 1000;
    await a.db.customStatement(
        "INSERT INTO transactions (transaction_pk, name, amount, category_fk, wallet_fk, date_created, paid, note, "
        "date_time_modified, income, skip_paid) VALUES ('t-new-a', 'Invented noodles', -12.5, '1', '0', ?, 1, '', ?, 0, 0)",
        [now, now]);
    expect(await txn(b, 't-new-a'), isNull);
    await sync(a);
    await tick();
    expect(await sync(b), 1);
    final t = await txn(b, 't-new-a');
    expect(t, isNotNull);
    expect(t!.name, 'Invented noodles');
    expect(t.amount, -12.5);
  });

  test('an edit made through /api/v2/store reaches phone A', () async {
    await tick();
    final cur = await store('GET', 'transaction/t1');
    final row = (cur is Map && cur['transaction'] is Map) ? cur['transaction'] : cur;
    await store('POST', 'transaction/t1/edit', body: {
      'seen': row['dateTimeModified'],
      'set': {'name': 'Lunch (fixed on the desk)', 'amount': -31.0},
    });
    expect((await txn(a, 't1'))!.name, 'Lunch');
    await tick();
    expect(await sync(a), 1);
    final t = await txn(a, 't1');
    expect(t!.name, 'Lunch (fixed on the desk)');
    expect(t.amount, -31.0);
  });

  test('a delete on phone A travels to phone B', () async {
    await tick();
    await use(a);
    expect(await txn(b, 't4'), isNotNull);
    await a.db.deleteTransaction('t4', updateSharedEntry: false);
    await leave(a);
    expect(await txn(a, 't4'), isNull);
    await sync(a);
    await tick();
    expect(await sync(b), 1);
    expect(await txn(b, 't4'), isNull);
  });

  test('a delete through /api/v2/store travels to both phones', () async {
    await tick();
    final cur = await store('GET', 'transaction/t6');
    final row = (cur is Map && cur['transaction'] is Map) ? cur['transaction'] : cur;
    await store('DELETE', 'transaction/t6?seen=${row['dateTimeModified']}');
    await tick();
    await sync(a);
    await sync(b);
    expect(await txn(a, 't6'), isNull);
    expect(await txn(b, 't6'), isNull);
    // and nothing else was lost on the way
    expect(await txn(b, 't-new-a'), isNotNull);
    expect((await txn(b, 't1'))!.name, 'Lunch (fixed on the desk)');
  });
}
