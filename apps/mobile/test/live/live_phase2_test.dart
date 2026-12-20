// Run by e2e/run.sh after the computer removed the phone. Skipped otherwise.
import 'dart:convert';
import 'dart:io';

import 'package:dumbo_mobile/dumbo_client.dart';
import 'package:flutter_test/flutter_test.dart';

const deviceFile = String.fromEnvironment('DUMBO_LIVE_DEVICE');
final skip = deviceFile.isEmpty ? 'needs a live sidecar: run apps/mobile/e2e/run.sh' : null;

void main() {
  test('once the computer removes this phone, every call says so', () async {
    final device = PairedDevice.fromJson(jsonDecode(File(deviceFile).readAsStringSync()))!;
    final api = DumboClient(device);
    await expectLater(api.history(), throwsA(isA<RevokedException>()));
    await expectLater(api.brief(), throwsA(isA<RevokedException>()));
    await expectLater(api.chatStream('hello').toList(), throwsA(isA<RevokedException>()));
    api.close();
  }, skip: skip);
}
