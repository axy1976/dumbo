// Runs INSIDE the app, on a simulator or device:  e2e/run_ios.sh  (or `flutter test integration_test -d <id>`).
// The first test needs nothing but the platform's secure storage; the second also needs a live computer
// (the script starts a throwaway one on loopback) and is skipped without one.
import 'package:dumbo_mobile/dumbo_client.dart';
import 'package:dumbo_mobile/main.dart';
import 'package:dumbo_mobile/pairing.dart';
import 'package:dumbo_mobile/screens/chat_screen.dart';
import 'package:dumbo_mobile/screens/pair_screen.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:integration_test/integration_test.dart';

const addr = String.fromEnvironment('DUMBO_LIVE_ADDR');
const codeText = String.fromEnvironment('DUMBO_LIVE_CODE');

Future<void> waitFor(WidgetTester t, Finder f, {int seconds = 30}) async {
  final end = DateTime.now().add(Duration(seconds: seconds));
  while (DateTime.now().isBefore(end)) {
    await t.pump(const Duration(milliseconds: 200));
    if (f.evaluate().isNotEmpty) return;
  }
  fail('timed out waiting for $f');
}

void main() {
  IntegrationTestWidgetsFlutterBinding.ensureInitialized();

  testWidgets('the real Keychain/Keystore keeps a key across vault instances and forgets it on clear', (t) async {
    final device = PairedDevice(host: '192.0.2.1', port: 8766, token: 'dmb_keychain_canary', fingerprint: 'cd' * 32, name: 'canary');
    await const SecureVault().clear();
    expect(await const SecureVault().load(), isNull);

    await const SecureVault().save(device);
    final back = await const SecureVault().load(); // a different instance: it can only have come from the platform
    expect(back, isNotNull);
    expect((back!.host, back.port, back.token, back.fingerprint, back.name), ('192.0.2.1', 8766, 'dmb_keychain_canary', 'cd' * 32, 'canary'));

    await const SecureVault().save(PairedDevice(host: 'h2', port: 2, token: 'dmb_second', fingerprint: 'ef' * 32, name: 'second'));
    expect((await const SecureVault().load())!.token, 'dmb_second'); // overwriting replaces, not appends

    await const SecureVault().clear();
    expect(await const SecureVault().load(), isNull);
  });

  testWidgets('the app pairs with the real computer through its own screens, and the key is in the Keychain afterwards', (t) async {
    await const SecureVault().clear();
    await t.pumpWidget(const DumboApp(vault: SecureVault()));
    await waitFor(t, find.byType(PairScreen), seconds: 15);

    await t.enterText(find.byKey(const Key('address')), addr);
    await t.enterText(find.byKey(const Key('code')), codeText);
    await t.enterText(find.byKey(const Key('name')), 'iOS simulator');
    await t.pump();
    await t.tap(find.byKey(const Key('pair')));
    await waitFor(t, find.byType(ChatScreen), seconds: 30);
    expect(find.byKey(const Key('pair-error')), findsNothing);

    final stored = await const SecureVault().load();
    expect(stored, isNotNull);
    expect(stored!.token, startsWith('dmb_'));
    expect(stored.fingerprint, matches(RegExp(r'^[0-9a-f]{64}$')));
    expect(pinOf(stored.fingerprint), PairingCode.tryParse(codeText)!.pin); // the pin the computer showed is this certificate's
    // The key is deliberately left in the Keychain: the script now relaunches the app cold and looks at it.
  }, skip: addr.isEmpty);
}
