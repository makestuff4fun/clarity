// "Sync with red": runs Cashew's own sync (syncClient.dart, _syncData) against
// clarity-server's /api/v2/sync/ when the switch is on and the phone is paired.
//
// Triggers: app start, resume, a few seconds after a local edit (debounced) and
// every 15 minutes while the app is open. Offline or failed: skipped quietly,
// tried again at the next trigger. A refusal from red (403, or 409
// schema_mismatch) turns the switch off with one message (claritySyncBackend.dart).
// Nothing about a row, and never the token, is logged.
import 'dart:async';

import 'package:budget/struct/backend/claritySyncBackend.dart';
import 'package:budget/struct/syncClient.dart';
import 'package:budget/widgets/navigationFramework.dart';
import 'package:budget/widgets/globalSnackbar.dart';
import 'package:budget/widgets/openSnackbar.dart';
import 'package:flutter/material.dart';

const Duration kClaritySyncInterval = Duration(minutes: 15);
const Duration kClaritySyncAfterEdit = Duration(seconds: 5);

Timer? _periodic;
Timer? _afterEdit;
bool _running = false;

/// Started once the app is up: the first sync, and the 15-minute timer.
void startClaritySync() {
  onClaritySyncRefused = (String message) => openSnackbar(SnackbarMessage(
        title: message,
        icon: Icons.sync_disabled_rounded,
        timeout: Duration(milliseconds: 6000),
      ));
  _periodic?.cancel();
  _periodic = Timer.periodic(kClaritySyncInterval, (_) {
    final state = WidgetsBinding.instance.lifecycleState;
    if (state == null || state == AppLifecycleState.resumed) claritySyncNow();
  });
  claritySyncNow();
}

/// A local edit: sync a few seconds after the last one.
void claritySyncSoon() {
  if (!claritySyncActive || _running) return;
  _afterEdit?.cancel();
  _afterEdit = Timer(kClaritySyncAfterEdit, claritySyncNow);
}

/// Runs one sync when "Sync with red" is on; never throws.
Future<void> claritySyncNow() async {
  if (!claritySyncActive || _running) return;
  final BuildContext? context = navigatorKey.currentContext;
  if (context == null) return;
  _running = true;
  try {
    errorSigningInDuringCloud = false;
    await syncData(context);
  } catch (e) {
    // The message is the server's error text or a network error: no rows, no token.
    print("Sync with red skipped: " + e.toString());
    // _syncData leaves these set when it throws part-way.
    canSyncData = true;
    loadingIndeterminateKey.currentState?.setVisibility(false);
    loadingProgressKey.currentState?.setProgressPercentage(0);
  } finally {
    _running = false;
  }
}

/// The switch was turned on: what _syncData needs, then a first sync.
Future<void> turnOnClaritySync() async {
  await setClaritySyncEnabled(true);
  errorSigningInDuringCloud = false;
  claritySyncNow();
}
