// Run by e2e/run.sh against a real sidecar (real model, throwaway data dir). Skipped otherwise.
import 'dart:convert';
import 'dart:io';

import 'package:dumbo_mobile/dumbo_client.dart';
import 'package:dumbo_mobile/models.dart';
import 'package:dumbo_mobile/pairing.dart';
import 'package:flutter_test/flutter_test.dart';

const addr = String.fromEnvironment('DUMBO_LIVE_ADDR');
const codeText = String.fromEnvironment('DUMBO_LIVE_CODE');
const outFile = String.fromEnvironment('DUMBO_LIVE_OUT');
final skip = addr.isEmpty ? 'needs a live sidecar: run apps/mobile/e2e/run.sh' : null;

void main() {
  late PairedDevice device;
  late DumboClient api;

  test('a code whose certificate half is wrong is refused before any secret is sent — and the real code still works afterwards', () async {
    final a = parseAddress(addr)!;
    final real = PairingCode.tryParse(codeText)!;
    final flipped = real.pin.substring(0, 7) + (real.pin.endsWith('0') ? '1' : '0');
    await expectLater(
      pairWithComputer(host: a.host, port: a.port, code: PairingCode(real.secret, flipped)),
      throwsA(isA<WrongComputerException>()),
    );
  }, skip: skip);

  test('pairs with the real computer: the pin Python computed matches the pin Dart computes from the real certificate', () async {
    final a = parseAddress(addr)!;
    device = await pairWithComputer(host: a.host, port: a.port, code: PairingCode.tryParse(codeText)!, deviceName: 'E2E phone');
    expect(device.token, startsWith('dmb_'));
    expect(pinOf(device.fingerprint), PairingCode.tryParse(codeText)!.pin);
    File(outFile).writeAsStringSync(jsonEncode(device.toJson()));
    api = DumboClient(device);
  }, skip: skip);

  test('the code is single-use: the same code pairs nobody else', () async {
    final a = parseAddress(addr)!;
    await expectLater(
      pairWithComputer(host: a.host, port: a.port, code: PairingCode.tryParse(codeText)!),
      throwsA(isA<DumboException>().having((e) => e.message, 'message', contains('code'))),
    );
  }, skip: skip);

  test('a real reply streams in token by token', () async {
    final sw = Stopwatch()..start();
    var firstMs = -1;
    final tokens = <String>[];
    DoneEvent? done;
    await for (final e in api.chatStream('Name three fruits, in one short sentence.')) {
      if (e is TokenEvent) {
        if (firstMs < 0) firstMs = sw.elapsedMilliseconds;
        tokens.add(e.text);
      } else if (e is DoneEvent) {
        done = e;
      }
    }
    // ignore: avoid_print
    print('first token after ${firstMs}ms, ${tokens.length} tokens, finished after ${sw.elapsedMilliseconds}ms');
    expect(tokens.length, greaterThan(3));
    expect(done, isNotNull);
    expect(done!.reply.response.trim(), isNotEmpty);
    expect(done.reply.response, contains(tokens.join().trim().split(' ').first));
    expect(firstMs, lessThan(sw.elapsedMilliseconds), reason: 'the first token must arrive before the last');
  }, skip: skip, timeout: const Timeout(Duration(minutes: 3)));

  test('Stop really stops: the computer is free again at once, and the partial reply is in the history', () async {
    var n = 0;
    final sub = api.chatStream('Write a very long story about a dragon, at least 500 words.').listen((e) {
      if (e is TokenEvent) n++;
    });
    final sw = Stopwatch()..start();
    while (n < 3 && sw.elapsed < const Duration(seconds: 90)) {
      await Future<void>.delayed(const Duration(milliseconds: 20));
    }
    expect(n, greaterThanOrEqualTo(3));
    await sub.cancel();
    final again = Stopwatch()..start();
    DoneEvent? done;
    await for (final e in api.chatStream('Say OK.')) {
      if (e is DoneEvent) done = e;
    }
    // ignore: avoid_print
    print('after Stop, the next question was answered in ${again.elapsedMilliseconds}ms');
    expect(done, isNotNull);
    expect(again.elapsed, lessThan(const Duration(seconds: 30)), reason: 'generation of the abandoned reply must have stopped');
    final turns = await api.history();
    final at = turns.indexWhere((t) => t.role == 'user' && t.content.contains('dragon'));
    expect(at, greaterThanOrEqualTo(0));
    final recorded = turns[at + 1].content; // what the computer kept of the abandoned reply
    // ignore: avoid_print
    print('the reply recorded after Stop is ${recorded.length} characters (a finished 500-word story is ~2800)');
    expect(recorded.length, lessThan(1200), reason: 'a story that ran to the end means Stop did not stop generation');
  }, skip: skip, timeout: const Timeout(Duration(minutes: 4)));

  test('"remind me…" gets a code-written offer; tapping saves exactly that; the brief lists it', () async {
    DoneEvent? done;
    await for (final e in api.chatStream('Remind me to call Mum tomorrow at 9am')) {
      if (e is DoneEvent) done = e;
    }
    final offer = done!.reply.suggestion!;
    expect((offer.kind, offer.text, offer.display), ('reminder', 'call Mum', 'Tomorrow, 9:00 AM'));
    expect(done.reply.response, contains('Nothing is saved until you confirm'));
    expect((await api.brief()).later.where((r) => r.text == 'call Mum'), isEmpty);
    final made = await api.createReminder(offer.sentence);
    expect(made.text, 'call Mum');
    final b = await api.brief();
    expect([...b.today, ...b.later].where((r) => r.id == made.id), hasLength(1));
    await api.snoozeReminder(made.id, 10);
    await api.doneReminder(made.id);
    await api.deleteReminder(made.id);
  }, skip: skip, timeout: const Timeout(Duration(minutes: 2)));

  test('what a phone may not do is refused by the gateway, whatever the token', () async {
    final a = parseAddress(addr)!;
    final client = pinnedHttpClient((fp) => fp == device.fingerprint);
    Future<int> status(String method, String path, {String? token}) async {
      final r = await client.openUrl(method, Uri(scheme: 'https', host: a.host, port: a.port, path: path));
      if (token != null) r.headers.set('authorization', 'Bearer $token');
      final resp = await r.close();
      await resp.drain<void>();
      return resp.statusCode;
    }

    for (final p in ['/api/memories', '/api/approvals', '/api/config', '/api/phone', '/api/audit', '/api/knowledge']) {
      expect(await status('GET', p, token: device.token), 404, reason: p);
    }
    expect(await status('POST', '/api/phone/pairing', token: device.token), 404);
    expect(await status('GET', '/api/history'), 401);
    expect(await status('GET', '/api/history', token: 'dmb_not_a_real_token'), 401);
    expect(await status('GET', '/api/health'), 200);
    client.close(force: true);
  }, skip: skip);
}
