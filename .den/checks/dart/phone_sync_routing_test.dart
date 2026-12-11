// Acceptance: clarity/phone-sync. Copied into budget/test/den_accept/ by check_phone_sync.sh.
// ClaritySyncBackend against a fake clarity-server on 127.0.0.1: "sync-*.sqlite" goes to
// /api/v2/sync, backups stay on /api/v1/backups, the "Sync with red" switch starts off (new
// install and upgrade), and a refusal from red turns it off with one message.
// Plain test(), never testWidgets: flutter_test's widget binding fakes every HttpClient.
import 'dart:convert';
import 'dart:io';
import 'dart:typed_data';

import 'package:budget/struct/backend/claritySyncBackend.dart';
import 'package:budget/struct/backend/syncBackend.dart';
import 'package:budget/struct/databaseGlobal.dart';
import 'package:budget/struct/settings.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

const tok = 'tok-fake-0000000000000000000000000000000000000';
late HttpServer server;
late String base;
final calls = <String>[];
int syncStatus = 200;
String syncCode = '';

Future<void> handle(HttpRequest req) async {
  await req.drain<void>();
  calls.add('${req.method} ${req.uri.path}${req.uri.hasQuery ? '?${req.uri.query}' : ''}');
  final r = req.response;
  r.headers.contentType = ContentType.json;
  final p = req.uri.path;
  if (req.headers.value('authorization') != 'Bearer $tok') {
    r.statusCode = 401;
    r.write(jsonEncode({'error': {'code': 'unauthorized', 'message': 'no'}}));
  } else if (p.startsWith('/api/v2/sync/') && syncStatus != 200) {
    r.statusCode = syncStatus;
    r.write(jsonEncode({'error': {'code': syncCode, 'message': 'refused'}}));
  } else if (req.method == 'POST' && p == '/api/v2/sync/upload') {
    r.write(jsonEncode({'id': 'd-0123456789abcdef', 'name': req.uri.queryParameters['name'], 'modified': 1765400000000,
      'bytes': 3, 'merged': {}, 'conflicts': 0}));
  } else if (req.method == 'GET' && p == '/api/v2/sync/files') {
    r.write(jsonEncode([{'id': 'store', 'name': 'sync-store.sqlite', 'modified': 1765400000123, 'bytes': 4096}]));
  } else if (req.method == 'GET' && p.startsWith('/api/v2/sync/file/')) {
    r.headers.contentType = ContentType.binary;
    r.add([1, 2, 3]);
  } else if (req.method == 'POST' && p == '/api/v1/backups') {
    r.write(jsonEncode({'id': 'b-1', 'sha256': 'a' * 64, 'bytes': 3, 'ts': 1765400000.0, 'device': 'phone'}));
  } else if (req.method == 'GET' && p == '/api/v1/backups') {
    r.write(jsonEncode({'backups': [{'id': 'b-1', 'sha256': 'a' * 64, 'bytes': 3, 'ts': 1765400000.0, 'device': 'phone'}]}));
  } else if (req.method == 'GET' && p.startsWith('/api/v1/backups/')) {
    r.headers.contentType = ContentType.binary;
    r.add([4, 5, 6]);
  } else {
    r.statusCode = 404;
  }
  await r.close();
}

Future<void> prefs(Map<String, Object> initial) async {
  SharedPreferences.setMockInitialValues(initial);
  sharedPreferences = await SharedPreferences.getInstance();
  appStateSettings = {'backupSync': true, 'hasSignedIn': true};
}

void main() {
  final backend = ClaritySyncBackend();

  setUp(() async {
    calls.clear();
    syncStatus = 200;
    syncCode = '';
    server = await HttpServer.bind(InternetAddress.loopbackIPv4, 0);
    base = 'http://127.0.0.1:${server.port}';
    server.listen(handle);
    await prefs({});
    await storeClarityPairing(tok, base);
    configureBackends(sync: backend);
  });
  tearDown(() async => server.close(force: true));

  test('the switch starts off on a new install', () async {
    await prefs({});
    expect(claritySyncEnabled, isFalse);
    expect(claritySyncActive, isFalse);
  });

  test('the switch starts off on upgrade, whatever the old settings say', () async {
    await prefs({
      'userSettings': jsonEncode({'backupSync': true, 'hasSignedIn': true, 'syncEveryChange': true}),
      'clarityServerToken': tok,
      'clarityServerUrl': 'http://127.0.0.1:1',
      'clientID': 'phone_a-1765400000000',
    });
    expect(clarityPaired, isTrue);
    expect(claritySyncEnabled, isFalse);
    expect(claritySyncActive, isFalse);
  });

  test('turning the switch on sets what _syncData needs', () async {
    appStateSettings['backupSync'] = false;
    await setClaritySyncEnabled(true);
    expect(claritySyncEnabled, isTrue);
    expect(claritySyncActive, isTrue);
    expect(appStateSettings['backupSync'], isTrue);
    expect(appStateSettings['hasSignedIn'], isTrue);
    await setClaritySyncEnabled(false);
    expect(appStateSettings['backupSync'], isFalse);
    expect(claritySyncActive, isFalse);
  });

  test('sync-*.sqlite uploads go to /api/v2/sync, backups to /api/v1/backups', () async {
    final s = await backend.uploadFile(name: 'sync-phone_a-1765400000000.sqlite', bytes: Uint8List.fromList([1, 2, 3]));
    expect(calls, ['POST /api/v2/sync/upload?name=sync-phone_a-1765400000000.sqlite']);
    expect(s.id, 'd-0123456789abcdef');
    expect(s.modifiedTime, DateTime.fromMillisecondsSinceEpoch(1765400000000));
    calls.clear();
    await backend.uploadFile(name: 'db-v48-phone_a.sqlite', bytes: Uint8List.fromList([1, 2, 3]));
    expect(calls, ['POST /api/v1/backups']);
  });

  test('listing: backups only while the switch is off; sync names list /api/v2/sync only', () async {
    final off = await backend.listFiles();
    expect(calls, ['GET /api/v1/backups']);
    expect(off.where((f) => f.name!.startsWith('sync-')), isEmpty);
    calls.clear();
    final only = await backend.listFiles(nameContains: 'sync-');
    expect(calls, ['GET /api/v2/sync/files']);
    expect(only.single.name, 'sync-store.sqlite');
    expect(only.single.id, 'store');
    expect(only.single.modifiedTime, DateTime.fromMillisecondsSinceEpoch(1765400000123));
    calls.clear();
    await setClaritySyncEnabled(true);
    final on = await backend.listFiles();
    expect(calls, ['GET /api/v1/backups', 'GET /api/v2/sync/files']);
    expect(on.map((f) => f.name).where((n) => n!.startsWith('sync-')), ['sync-store.sqlite']);
  });

  test('downloads: sync ids from /api/v2/sync, backup ids from /api/v1/backups', () async {
    expect(await backend.downloadFile('store'), [1, 2, 3]);
    expect(await backend.downloadFile('d-0123456789abcdef'), [1, 2, 3]);
    expect(await backend.downloadFile('b-1'), [4, 5, 6]);
    expect(calls, ['GET /api/v2/sync/file/store', 'GET /api/v2/sync/file/d-0123456789abcdef', 'GET /api/v1/backups/b-1']);
  });

  test('deleting a sync file is a quiet no-op; backups still cannot be deleted', () async {
    await backend.deleteFile('store');
    await backend.deleteFile('d-0123456789abcdef');
    expect(calls, isEmpty);
    expect(() => backend.deleteFile('b-1'), throwsA(anything));
  });

  for (final refusal in [(403, 'missing_scope'), (409, 'schema_mismatch')]) {
    test('a ${refusal.$1} ${refusal.$2} turns the switch off with one message', () async {
      final shown = <String>[];
      onClaritySyncRefused = shown.add;
      await setClaritySyncEnabled(true);
      syncStatus = refusal.$1;
      syncCode = refusal.$2;
      await expectLater(backend.listFiles(nameContains: 'sync-'), throwsA(anything));
      await expectLater(backend.uploadFile(name: 'sync-x.sqlite', bytes: Uint8List(3)), throwsA(anything));
      expect(claritySyncEnabled, isFalse);
      expect(appStateSettings['backupSync'], isFalse);
      expect(shown.length, 1);
      expect(shown.single, startsWith('Sync with red is off'));
      expect(shown.single, isNot(contains(tok)));
    });
  }

  test('offline or a server error leaves the switch on (skipped, tried next time)', () async {
    await setClaritySyncEnabled(true);
    syncStatus = 500;
    syncCode = 'internal';
    await expectLater(backend.listFiles(nameContains: 'sync-'), throwsA(anything));
    expect(claritySyncEnabled, isTrue);
    await server.close(force: true);
    await expectLater(backend.listFiles(nameContains: 'sync-'), throwsA(anything));
    expect(claritySyncEnabled, isTrue);
  });
}
