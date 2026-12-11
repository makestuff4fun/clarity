import 'package:budget/functions.dart';
import 'package:budget/pages/accountsPage.dart';
import 'package:budget/pages/autoTransactionsPageEmail.dart';
import 'package:budget/struct/currencyFunctions.dart';
import 'package:budget/struct/iconObjects.dart';
import 'package:budget/struct/keyboardIntents.dart';
import 'package:budget/struct/logging.dart';
import 'package:budget/struct/startupGuard.dart';
import 'package:budget/struct/denHook.dart';
import 'package:flutter/services.dart';
import 'package:path_provider/path_provider.dart';
import 'dart:io';
import 'package:budget/widgets/fadeIn.dart';
import 'package:budget/struct/languageMap.dart';
import 'package:budget/struct/initializeBiometrics.dart';
import 'package:budget/struct/backend/claritySyncBackend.dart';
import 'package:budget/struct/claritySync.dart';
import 'package:budget/struct/backend/syncBackend.dart';
import 'package:budget/widgets/util/appLinks.dart';
import 'package:budget/widgets/util/onAppResume.dart';
import 'package:budget/widgets/util/watchForDayChange.dart';
import 'package:budget/widgets/watchAllWallets.dart';
import 'package:budget/database/tables.dart';
import 'package:budget/struct/databaseGlobal.dart';
import 'package:budget/struct/settings.dart';
import 'package:budget/struct/notificationsGlobal.dart';
import 'package:budget/widgets/navigationSidebar.dart';
import 'package:budget/widgets/globalLoadingProgress.dart';
import 'package:budget/struct/scrollBehaviorOverride.dart';
import 'package:budget/widgets/globalSnackbar.dart';
import 'package:budget/struct/initializeNotifications.dart';
import 'package:budget/widgets/navigationFramework.dart';
import 'package:budget/widgets/restartApp.dart';
import 'package:budget/struct/customDelayedCurve.dart';
import 'package:flutter/foundation.dart';
import 'package:flutter/material.dart';
import 'package:budget/colors.dart';
import 'package:shared_preferences/shared_preferences.dart';
import 'package:device_preview/device_preview.dart';
import 'package:timezone/data/latest_all.dart' as tz;
import 'package:timezone/timezone.dart' as tz;
import 'package:flutter_timezone/flutter_timezone.dart';
import 'package:easy_localization/easy_localization.dart';

// Requires hot restart when changed
bool enableDevicePreview = false && kDebugMode;
bool allowDebugFlags = true || kIsWeb;
bool allowDangerousDebugFlags = kDebugMode;

void main() async {
  // A failure here is never silent: see struct/startupGuard.dart.
  captureLogs(() async {
    WidgetsFlutterBinding.ensureInitialized();
    entireAppLoaded = false;
    await runStartup(
      steps: clarityStartupSteps(),
      app: () => DevicePreview(
        enabled: enableDevicePreview,
        builder: (context) => InitializeLocalizations(
          child: RestartApp(
            child: InitializeApp(key: appStateKey),
          ),
        ),
      ),
      onStarted: () => Future.delayed(Duration(seconds: 5), () {
        clarityAutoBackup();
        startClaritySync();
      }),
    );
  }, onError: handleStartupZoneError);
}

/// What main() does before runApp. Essential steps failing show "Clarity could not start";
/// optional ones log and fall back to a default so the app still opens.
List<StartupStep> clarityStartupSteps() => [
      StartupStep("translations", () => EasyLocalization.ensureInitialized()),
      StartupStep("preferences", () async {
        sharedPreferences = await SharedPreferences.getInstance();
      }),
      StartupStep("database", () async {
        database = await constructDb('db');
      }),
      StartupStep("notifications", () async {
        notificationPayload = await initializeNotifications();
      }, essential: false, fallback: () => notificationPayload = null),
      StartupStep("currency names", () => loadCurrencyJSON(),
          essential: false, fallback: () => currenciesJSON = {}),
      StartupStep("language names", () => loadLanguageNamesJSON(),
          essential: false, fallback: () => languageNamesJSON = {}),
      StartupStep("settings", () => initializeSettings()),
      StartupStep("backends", () {
        if (!kIsWeb) configureBackends(sync: ClaritySyncBackend());
      }),
      StartupStep("time zone", () async {
        tz.initializeTimeZones();
        final String locationName =
            (await FlutterTimezone.getLocalTimezone()).identifier;
        tz.setLocalLocation(tz.getLocation(locationName));
      }, essential: false, fallback: () => tz.setLocalLocation(tz.UTC)),
      StartupStep("icon order", () {
        iconObjects.sort((a, b) => (a.mostLikelyCategoryName ?? a.icon)
            .compareTo((b.mostLikelyCategoryName ?? b.icon)));
      }, essential: false),
      StartupStep("den hook", () async {
        if (!kIsWeb && Platform.isAndroid) {
          registerDenHookChannel(
              ServicesBinding.instance.defaultBinaryMessenger,
              await clarityDenHook());
        }
      }, essential: false),
      StartupStep("refresh rate", () {
        setHighRefreshRate();
      }, essential: false),
    ];

/// The den-app hook (struct/denHook.dart) over this app's own database.
Future<DenHook> clarityDenHook() async {
  final dir = await getApplicationDocumentsDirectory();
  return DenHook(
    ids: DenHookFileIdStore(File(dir.path + "/den_hook_ids.json")),
    version: () => packageInfoGlobal?.version ?? "",
    versionCode: () => int.tryParse(packageInfoGlobal?.buildNumber ?? "") ?? 0,
    afterWrite: () => clarityAutoBackup(),
  );
}

/// The headless entrypoint DenHookProvider starts when den-app calls and Clarity is not
/// open: no runApp, no window. Opens what the add path needs, then answers the channel.
@pragma('vm:entry-point')
void denHookMain() async {
  WidgetsFlutterBinding.ensureInitialized();
  const wanted = {"preferences", "database", "settings", "backends", "time zone"};
  for (final step in clarityStartupSteps().where((s) => wanted.contains(s.name))) {
    try {
      await step.run();
    } catch (e, stack) {
      logStartupError("den hook startup " + step.name, e, stack);
      if (step.essential) return; // the provider answers busy after 10 s
    }
  }
  registerDenHookChannel(
      ServicesBinding.instance.defaultBinaryMessenger, await clarityDenHook());
}

GlobalKey<_InitializeAppState> appStateKey = GlobalKey();
GlobalKey<PageNavigationFrameworkState> pageNavigationFrameworkKey =
    GlobalKey();

class InitializeApp extends StatefulWidget {
  InitializeApp({Key? key}) : super(key: key);

  @override
  State<InitializeApp> createState() => _InitializeAppState();
}

class _InitializeAppState extends State<InitializeApp> {
  void refreshAppState() {
    setState(() {});
  }

  @override
  Widget build(BuildContext context) {
    return App(key: ValueKey("Main App"));
  }
}

class App extends StatelessWidget {
  const App({Key? key}) : super(key: key);

  @override
  Widget build(BuildContext context) {
    print("Rebuilt Material App");
    return MaterialApp(
      showPerformanceOverlay: kProfileMode,
      localizationsDelegates: context.localizationDelegates,
      supportedLocales: context.supportedLocales,
      locale:
          enableDevicePreview ? DevicePreview.locale(context) : context.locale,
      shortcuts: shortcuts,
      actions: keyboardIntents,
      themeAnimationDuration: Duration(milliseconds: 400),
      themeAnimationCurve: CustomDelayedCurve(),
      key: ValueKey('ClarityAppMain'),
      title: 'Clarity',
      theme: getLightTheme(),
      darkTheme: getDarkTheme(),
      scrollBehavior: ScrollBehaviorOverride(),
      themeMode: getSettingConstants(appStateSettings)["theme"],
      home: HandleWillPopScope(
        child: Stack(
          children: [
            Row(
              children: [
                NavigationSidebar(key: sidebarStateKey),
                Expanded(
                    child: Stack(
                  children: [
                    InitialPageRouteNavigator(),
                    GlobalSnackbar(key: snackbarKey),
                  ],
                )),
              ],
            ),
            EnableSignInWithGoogleFlyIn(),
            GlobalLoadingIndeterminate(key: loadingIndeterminateKey),
            GlobalLoadingProgress(key: loadingProgressKey),
          ],
        ),
      ),
      builder: (context, child) {
        if (kReleaseMode) {
          ErrorWidget.builder = (FlutterErrorDetails errorDetails) {
            return Container(color: Colors.transparent);
          };
        }

        Widget mainWidget = OnAppResume(
          updateGlobalAppLifecycleState: true,
          onAppResume: () async {
            await setHighRefreshRate();
            clarityAutoBackup();
            claritySyncNow();
          },
          child: InitializeBiometrics(
            child: InitializeNotificationService(
              child: InitializeAppLinks(
                child: WatchForDayChange(
                  child: WatchSelectedWalletPk(
                    child: WatchAllWallets(
                      child: child ?? SizedBox.shrink(),
                    ),
                  ),
                ),
              ),
            ),
          ),
        );

        if (kIsWeb) {
          return FadeIn(
              duration: Duration(milliseconds: 1000), child: mainWidget);
        } else {
          return mainWidget;
        }
      },
      // ),
    );
  }
}
