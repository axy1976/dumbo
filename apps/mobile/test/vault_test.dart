import 'dart:convert';

import 'package:dumbo_mobile/dumbo_client.dart';
import 'package:flutter/foundation.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';

/// [SecureVault] over the real plugin API, with the platform side replaced: it keeps what the plugin
/// would keep in the Keychain / Keystore, or refuses the way a Keychain without its entitlement does.
void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  const channel = MethodChannel('plugins.it_nomads.com/flutter_secure_storage');
  final stored = <String, String>{};
  PlatformException? refuse;
  final calls = <String>[];
  final optionsSeen = <Object?>[];

  setUp(() {
    stored.clear();
    refuse = null;
    calls.clear();
    optionsSeen.clear();
    TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger.setMockMethodCallHandler(channel, (call) async {
      calls.add(call.method);
      final e = refuse;
      if (e != null) throw e;
      final args = (call.arguments as Map).cast<String, Object?>();
      optionsSeen.add(args['options']);
      switch (call.method) {
        case 'write':
          stored[args['key'] as String] = args['value'] as String;
          return null;
        case 'read':
          return stored[args['key']];
        case 'delete':
          stored.remove(args['key']);
          return null;
      }
      return null;
    });
  });

  tearDown(() => TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger.setMockMethodCallHandler(channel, null));

  final device = PairedDevice(host: '192.168.1.5', port: 8766, token: 'dmb_secret_token', fingerprint: 'ab' * 32, name: 'Mac');
  final noEntitlement = PlatformException(code: 'Unexpected security result code', message: 'Code: -34018, Message: A required entitlement is not present.');

  test('what is saved is read back, and cleared', () async {
    const vault = SecureVault();
    expect(await vault.load(), isNull);
    await vault.save(device);
    final back = (await vault.load())!;
    expect((back.host, back.port, back.token, back.fingerprint, back.name), ('192.168.1.5', 8766, 'dmb_secret_token', 'ab' * 32, 'Mac'));
    await vault.clear();
    expect(await vault.load(), isNull);
  });

  test('on iOS the key is kept "this device only", so a restored backup does not clone the pairing', () async {
    debugDefaultTargetPlatformOverride = TargetPlatform.iOS; // the plugin picks its options by platform
    addTearDown(() => debugDefaultTargetPlatformOverride = null);
    await const SecureVault().save(device);
    await const SecureVault().load();
    await const SecureVault().clear();
    expect(optionsSeen, hasLength(3));
    for (final o in optionsSeen) {
      expect((o as Map)['accessibility'], 'first_unlock_this_device');
    }
  });

  test('the key is stored as one JSON entry under one name', () async {
    await const SecureVault().save(device);
    expect(stored.keys, ['dumbo.paired-device']);
    expect((jsonDecode(stored.values.single) as Map)['token'], 'dmb_secret_token');
  });

  test('a damaged stored value is treated as "not paired", not a crash', () async {
    stored['dumbo.paired-device'] = '{not json';
    expect(await const SecureVault().load(), isNull);
    stored['dumbo.paired-device'] = jsonEncode({'host': 'h', 'port': 1, 'token': 't', 'fingerprint': 'short'});
    expect(await const SecureVault().load(), isNull);
  });

  test('a Keychain without its entitlement is a VaultException that says what happened — on load, save and clear', () async {
    refuse = noEntitlement;
    for (final op in <Future<Object?> Function()>[
      () => const SecureVault().load(),
      () => const SecureVault().save(device),
      () => const SecureVault().clear(),
    ]) {
      await expectLater(
        op(),
        throwsA(isA<VaultException>()
            .having((e) => e.detail, 'detail', allOf(contains('-34018'), contains('entitlement')))
            .having((e) => e.message, 'message', isNot(anyOf(contains('dmb_'), contains('entitlement'))))),
      );
    }
    expect(calls, ['read', 'write', 'delete']);
  });

  test('the key never appears in an error', () async {
    refuse = PlatformException(code: 'x', message: 'failed writing ${jsonEncode(device.toJson())}');
    try {
      await const SecureVault().save(device);
      fail('should have thrown');
    } on VaultException catch (e) {
      // the platform's message is passed on as detail; our own message carries nothing sensitive
      expect(e.message, isNot(contains('dmb_secret_token')));
    }
  });

  test('a long platform message is cut, not dumped on the screen', () async {
    refuse = PlatformException(code: 'c', message: 'm' * 5000);
    await expectLater(const SecureVault().load(), throwsA(isA<VaultException>().having((e) => e.detail.length, 'detail length', lessThanOrEqualTo(200))));
  });
}
