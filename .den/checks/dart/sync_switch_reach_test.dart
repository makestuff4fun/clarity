// Acceptance: clarity-sync-switch-reach. Copied into budget/test/den_accept/ by
// check_sync_switch_reach.sh. Settings > Backups (SettingsBackupsSection, the section
// SettingsPageContent renders) shows the "Sync with red" switch and a "Backups on red" row
// when red is the sync backend; the switch is the same ClaritySyncSwitch BackupManagement uses,
// so toggling it runs turnOnClaritySync / setClaritySyncEnabled. Invented token, no network.
import 'package:budget/struct/backend/claritySyncBackend.dart';
import 'package:budget/struct/backend/syncBackend.dart';
import 'package:budget/struct/databaseGlobal.dart';
import 'package:budget/struct/settings.dart';
import 'package:budget/widgets/accountAndBackup.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

const tok = 'tok-fake-0000000000000000000000000000000000000';

class OtherBackend implements SyncBackend {
  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

Future<void> prefs(Map<String, Object> initial) async {
  SharedPreferences.setMockInitialValues(initial);
  sharedPreferences = await SharedPreferences.getInstance();
  appStateSettings = {'backupSync': false, 'hasSignedIn': false, 'outlinedIcons': false};
}

Widget settingsBackups() => MaterialApp(
      home: Scaffold(
        body: ListView(children: [
          SettingsBackupsSection(
            header: const Text('Backups', key: ValueKey('backups-header')),
            children: const [Text('Export Clarity Data File'), Text('Import Clarity Data File')],
          ),
        ]),
      ),
    );

void main() {
  setUp(() async {
    await prefs({});
    configureBackends(sync: ClaritySyncBackend());
  });

  Future<void> pair() => storeClarityPairing(tok, 'http://127.0.0.1:1');

  testWidgets('paired: the switch and "Backups on red" sit under the Backups header, switch off',
      (t) async {
    await pair();
    await t.pumpWidget(settingsBackups());
    await t.pumpAndSettle(); // SettingsContainerSwitch.initState schedules a zero-delay timer
    final sw = find.byKey(const ValueKey('claritySyncWithRed'));
    final row = find.text('Backups on red');
    expect(sw, findsOneWidget);
    expect(row, findsOneWidget);
    expect(find.text('Sync with red'), findsOneWidget);
    expect(find.text('Keeps this phone and the records on red the same, both ways'), findsOneWidget);
    final header = t.getTopLeft(find.byKey(const ValueKey('backups-header'))).dy;
    final import = t.getTopLeft(find.text('Import Clarity Data File')).dy;
    expect(t.getTopLeft(sw).dy, greaterThan(header));
    expect(t.getTopLeft(sw).dy, greaterThan(import));
    expect(t.getTopLeft(row).dy, greaterThan(t.getTopLeft(sw).dy));
    final Switch s = t.widget(find.descendant(of: sw, matching: find.byType(Switch)));
    expect(s.value, isFalse);
    expect(s.onChanged, isNotNull);
    expect(claritySyncEnabled, isFalse);
  });

  testWidgets('toggling the switch runs the BackupManagement turn-on path, and off again', (t) async {
    await pair();
    await t.pumpWidget(settingsBackups());
    await t.pumpAndSettle(); // SettingsContainerSwitch.initState schedules a zero-delay timer
    final sw = find.byKey(const ValueKey('claritySyncWithRed'));
    await t.tap(find.descendant(of: sw, matching: find.byType(Switch)));
    await t.pumpAndSettle();
    // turnOnClaritySync -> setClaritySyncEnabled(true): the switch, and what _syncData checks
    expect(claritySyncEnabled, isTrue);
    expect(claritySyncActive, isTrue);
    expect(appStateSettings['backupSync'], isTrue);
    expect(appStateSettings['hasSignedIn'], isTrue);
    final Switch on = t.widget(find.descendant(of: sw, matching: find.byType(Switch)));
    expect(on.value, isTrue);
    await t.tap(find.descendant(of: sw, matching: find.byType(Switch)));
    await t.pumpAndSettle();
    expect(claritySyncEnabled, isFalse);
    expect(appStateSettings['backupSync'], isFalse);
  });

  testWidgets('the same ClaritySyncSwitch is what BackupManagement shows', (t) async {
    await pair();
    // The static handler is the one both places call.
    await ClaritySyncSwitch.onSwitched(true);
    expect(claritySyncEnabled, isTrue);
    await ClaritySyncSwitch.onSwitched(false);
    expect(claritySyncEnabled, isFalse);
  });

  testWidgets('unpaired: shown disabled with "Pair with red first"; a tap opens pairing',
      (t) async {
    int pairs = 0;
    await t.pumpWidget(MaterialApp(
      home: Scaffold(
        body: ClaritySyncSwitch(onPair: (_) async => pairs++),
      ),
    ));
    final sw = find.byKey(const ValueKey('claritySyncWithRed'));
    expect(sw, findsOneWidget);
    expect(find.text('Pair with red first'), findsOneWidget);
    final Switch s = t.widget(find.descendant(of: sw, matching: find.byType(Switch)));
    expect(s.value, isFalse);
    expect(s.onChanged, isNull); // disabled
    await t.tap(sw);
    await t.pump();
    expect(pairs, 1);
    expect(claritySyncEnabled, isFalse);
  });

  testWidgets('unpaired Settings: both rows still show, the row says pair first', (t) async {
    await t.pumpWidget(settingsBackups());
    await t.pumpAndSettle(); // SettingsContainerSwitch.initState schedules a zero-delay timer
    expect(find.byKey(const ValueKey('claritySyncWithRed')), findsOneWidget);
    expect(find.text('Backups on red'), findsOneWidget);
    expect(find.text('Pair with red first'), findsNWidgets(2));
  });

  testWidgets('another sync backend: neither the switch nor the row', (t) async {
    await pair();
    configureBackends(sync: OtherBackend());
    await t.pumpWidget(settingsBackups());
    await t.pumpAndSettle(); // SettingsContainerSwitch.initState schedules a zero-delay timer
    expect(find.byKey(const ValueKey('claritySyncWithRed')), findsNothing);
    expect(find.text('Backups on red'), findsNothing);
    expect(find.text('Import Clarity Data File'), findsOneWidget);
  });
}
