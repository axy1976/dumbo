import 'dart:async';
import 'dart:convert';
import 'dart:io';

import 'package:dumbo_mobile/dumbo_client.dart';
import 'package:dumbo_mobile/models.dart';
import 'package:dumbo_mobile/pairing.dart';
import 'package:flutter_test/flutter_test.dart';

import 'support/tls_server.dart';

void main() {
  late Directory tmp;
  late TestCert good;
  late TestCert other;
  TestServer? server;

  setUpAll(() async {
    tmp = await Directory.systemTemp.createTemp('dumbo-mobile-test-');
    good = await TestCert.create(tmp, 'good');
    other = await TestCert.create(tmp, 'other');
  });
  tearDownAll(() => tmp.delete(recursive: true));
  tearDown(() async => server?.stop());

  PairedDevice deviceFor(TestServer s, {String? fingerprint, String token = 'dmb_token'}) =>
      PairedDevice(host: '127.0.0.1', port: s.port, token: token, fingerprint: fingerprint ?? good.fingerprint, name: 'Test');

  group('pairing', () {
    test('checks the certificate before sending the secret, then returns a pinned device', () async {
      server = await TestServer.start(good, (req, seen) => json(req, 201, {'token': 'dmb_abc', 'device': {'id': 'dev_1'}}));
      final code = PairingCode('ABCD2345', pinOf(good.fingerprint));
      final d = await pairWithComputer(host: '127.0.0.1', port: server!.port, code: code, deviceName: 'Sam’s phone');
      expect((d.token, d.fingerprint, d.name, d.port), ('dmb_abc', good.fingerprint, 'Sam’s phone', server!.port));
      expect(server!.seen, hasLength(1));
      expect(server!.seen.single.method, 'POST');
      expect(server!.seen.single.path, '/api/pair');
      expect(jsonDecode(server!.seen.single.body), {'code': 'ABCD2345', 'name': 'Sam’s phone'}); // the secret half only, never the pin
      expect(server!.seen.single.authorization, isNull);
    });

    test('a different machine on the network never receives the secret', () async {
      server = await TestServer.start(other, (req, seen) => json(req, 201, {'token': 'dmb_evil'}));
      final code = PairingCode('ABCD2345', pinOf(good.fingerprint)); // the code on the real computer's screen
      await expectLater(
        pairWithComputer(host: '127.0.0.1', port: server!.port, code: code),
        throwsA(isA<WrongComputerException>()),
      );
      expect(server!.seen, isEmpty, reason: 'not even a request reached it');
    });

    test('a refused code is explained in the computer’s own words', () async {
      server = await TestServer.start(good, (req, seen) => json(req, 403, {'error': {'code': 'bad_code', 'message': "That code didn't work. Make a new one on the computer."}}));
      await expectLater(
        pairWithComputer(host: '127.0.0.1', port: server!.port, code: PairingCode('ABCD2345', pinOf(good.fingerprint))),
        throwsA(isA<DumboException>().having((e) => e.message, 'message', contains('Make a new one'))),
      );
    });

    test('nobody home is a plain sentence, not a stack trace', () async {
      final s = await TestServer.start(good, (r, s) async {});
      final port = s.port;
      await s.stop();
      await expectLater(
        pairWithComputer(host: '127.0.0.1', port: port, code: PairingCode('ABCD2345', pinOf(good.fingerprint))),
        throwsA(isA<DumboException>().having((e) => e.message, 'message', contains("Can't reach your computer"))),
      );
    });

    test('a reply with no token is not accepted', () async {
      server = await TestServer.start(good, (req, seen) => json(req, 201, {'device': {}}));
      await expectLater(
        pairWithComputer(host: '127.0.0.1', port: server!.port, code: PairingCode('ABCD2345', pinOf(good.fingerprint))),
        throwsA(isA<DumboException>()),
      );
    });
  });

  group('the pinned client', () {
    test('talks to the computer it was paired with, sending its token', () async {
      server = await TestServer.start(good, (req, seen) => json(req, 200, {'messages': [{'role': 'user', 'content': 'hi'}, {'role': 'assistant', 'content': 'hello'}]}));
      final api = DumboClient(deviceFor(server!));
      final turns = await api.history();
      expect([for (final t in turns) (t.role, t.content)], [('user', 'hi'), ('assistant', 'hello')]);
      expect(server!.seen.single.authorization, 'Bearer dmb_token');
      expect(server!.seen.single.path, '/api/history?limit=100');
      api.close();
    });

    test('refuses a certificate that is not the pinned one — and sends nothing, token included', () async {
      server = await TestServer.start(other, (req, seen) => json(req, 200, {'messages': []}));
      final api = DumboClient(deviceFor(server!)); // pinned to `good`, but `other` answers
      await expectLater(api.history(), throwsA(isA<WrongComputerException>()));
      await expectLater(api.brief(), throwsA(isA<WrongComputerException>()));
      await expectLater(api.chatStream('hello').toList(), throwsA(isA<WrongComputerException>()));
      expect(server!.seen, isEmpty);
      api.close();
    });

    test('a pin that differs by one character is refused', () async {
      server = await TestServer.start(good, (req, seen) => json(req, 200, {'messages': []}));
      final almost = good.fingerprint.substring(0, 63) + (good.fingerprint.endsWith('0') ? '1' : '0');
      final api = DumboClient(deviceFor(server!, fingerprint: almost));
      await expectLater(api.history(), throwsA(isA<WrongComputerException>()));
      expect(server!.seen, isEmpty);
      api.close();
    });

    test('a 401 means this phone was removed', () async {
      server = await TestServer.start(good, (req, seen) => json(req, 401, {'error': {'code': 'unauthorized', 'message': 'Missing or invalid token'}}));
      final api = DumboClient(deviceFor(server!));
      await expectLater(api.history(), throwsA(isA<RevokedException>()));
      await expectLater(api.chatStream('hi').toList(), throwsA(isA<RevokedException>()));
      api.close();
    });

    test('other refusals read as sentences', () async {
      var n = 0;
      final replies = [
        (429, {'error': {'code': 'slow_down', 'message': 'Too many attempts. Try again in a minute.'}}),
        (404, {'error': {'code': 'not_found', 'message': 'Not found'}}),
        (400, {'detail': 'I need a time — like “tomorrow at 9am”.'}),
        (500, {'error': {'code': 'internal', 'message': 'Internal error'}}),
      ];
      server = await TestServer.start(good, (req, seen) async {
        final r = replies[n++];
        await json(req, r.$1, r.$2);
      });
      final api = DumboClient(deviceFor(server!));
      for (final want in ['Too many attempts', 'Not found', 'I need a time', 'Internal error']) {
        await expectLater(api.brief(), throwsA(isA<DumboException>().having((e) => e.message, 'message', contains(want))));
      }
      api.close();
    });

    test('an error page that is not JSON still reads as a sentence', () async {
      server = await TestServer.start(good, (req, seen) async {
        req.response
          ..statusCode = 502
          ..write('<html>bad gateway</html>');
        await req.response.close();
      });
      final api = DumboClient(deviceFor(server!));
      await expectLater(api.brief(), throwsA(isA<DumboException>().having((e) => e.message, 'message', contains('(502)'))));
      api.close();
    });
  });

  group('streaming chat', () {
    Future<void> sse(HttpRequest req, List<String> frames) async {
      req.response
        ..bufferOutput = false
        ..statusCode = 200
        ..headers.contentType = ContentType('text', 'event-stream');
      for (final f in frames) {
        req.response.write(f);
        await req.response.flush();
      }
      await req.response.close();
    }

    test('tokens arrive as they are sent, then the finished reply with its extras', () async {
      server = await TestServer.start(good, (req, seen) => sse(req, [
            'event: token\ndata: {"t": "Hel"}\n\n',
            'event: token\ndata: {"t": "lo"}\n\n',
            'event: done\ndata: ${jsonEncode({
              'response': 'Hello there',
              'sources': [
                {'file': 'notes/a.md'},
                {'file': 'notes/a.md'},
                {'file': 'b.md'}
              ],
              'suggestion': {'kind': 'reminder', 'sentence': 'call Mum tomorrow at 9am', 'text': 'call Mum', 'display': 'Tomorrow, 9:00 AM'},
              'fallback': false,
            })}\n\n',
          ]));
      final api = DumboClient(deviceFor(server!));
      final events = await api.chatStream('hi there').toList();
      expect(events.whereType<TokenEvent>().map((e) => e.text), ['Hel', 'lo']);
      final done = events.last as DoneEvent;
      expect(done.reply.response, 'Hello there');
      expect(done.reply.lookedAt, ['notes/a.md', 'b.md']);
      expect(done.reply.suggestion?.sentence, 'call Mum tomorrow at 9am');
      expect(server!.seen.single.path, '/api/chat/stream');
      expect(jsonDecode(server!.seen.single.body), {'message': 'hi there'});
      api.close();
    });

    test('tokens are delivered while the reply is still being written, not all at the end', () async {
      final release = Completer<void>();
      server = await TestServer.start(good, (req, seen) async {
        req.response
          ..bufferOutput = false
          ..statusCode = 200
          ..headers.contentType = ContentType('text', 'event-stream');
        req.response.write('event: token\ndata: {"t": "first"}\n\n');
        await req.response.flush();
        await release.future.timeout(const Duration(seconds: 5)); // the phone must have shown "first" by now
        req.response.write('event: done\ndata: {"response": "first and last"}\n\n');
        await req.response.close();
      });
      final api = DumboClient(deviceFor(server!));
      final seenText = <String>[];
      await for (final e in api.chatStream('x')) {
        if (e is TokenEvent) {
          seenText.add(e.text);
          release.complete();
        }
      }
      expect(seenText, ['first']);
      api.close();
    });

    test('an error event becomes a sentence', () async {
      server = await TestServer.start(good, (req, seen) => sse(req, ['event: error\ndata: {"code": "internal", "message": "Generation failed"}\n\n']));
      final api = DumboClient(deviceFor(server!));
      await expectLater(api.chatStream('x').toList(), throwsA(isA<DumboException>().having((e) => e.message, 'message', 'Generation failed')));
      api.close();
    });

    test('a connection that ends before "done" is reported, not treated as finished', () async {
      server = await TestServer.start(good, (req, seen) => sse(req, ['event: token\ndata: {"t": "Hel"}\n\n']));
      final api = DumboClient(deviceFor(server!));
      final got = <ChatEvent>[];
      await expectLater(
        api.chatStream('x').listen(got.add).asFuture<void>(),
        throwsA(isA<DumboException>().having((e) => e.message, 'message', contains('dropped'))),
      );
      expect(got.whereType<TokenEvent>().single.text, 'Hel');
      api.close();
    });

    test('Stop closes the connection, so the computer can stop generating', () async {
      final closed = Completer<void>();
      server = await TestServer.start(good, (req, seen) async {
        req.response
          ..bufferOutput = false // (a test-server detail: otherwise dart:io holds the bytes until it closes)
          ..statusCode = 200
          ..headers.contentType = ContentType('text', 'event-stream');
        req.response.write('event: token\ndata: {"t": "Hel"}\n\n');
        await req.response.flush();
        // keep talking until the phone hangs up
        try {
          for (var i = 0; i < 200; i++) {
            await Future<void>.delayed(const Duration(milliseconds: 25));
            req.response.write('event: token\ndata: {"t": "."}\n\n');
            await req.response.flush();
          }
        } catch (_) {
          if (!closed.isCompleted) closed.complete();
        }
      });
      final api = DumboClient(deviceFor(server!));
      final first = Completer<void>();
      final sub = api.chatStream('long one').listen((e) {
        if (!first.isCompleted) first.complete();
      });
      await first.future.timeout(const Duration(seconds: 5));
      await sub.cancel();
      await closed.future.timeout(const Duration(seconds: 5), onTimeout: () => fail('the server was never told the phone hung up'));
      api.close();
    });
  });

  group('reminders and the brief', () {
    test('each call goes to the route the gateway allows, with the right method and body', () async {
      server = await TestServer.start(good, (req, seen) {
        final body = seen.path.startsWith('/api/brief')
            ? {'greeting': 'Good morning', 'summary': 'Nothing is due.', 'due': [], 'today': [], 'later': []}
            : {'id': 'rem_ab12', 'text': 'call Mum', 'state': 'upcoming', 'when': 'Tomorrow, 9:00 AM', 'repeat': null};
        return json(req, seen.method == 'POST' && seen.path == '/api/reminders' ? 201 : 200, body);
      });
      final api = DumboClient(deviceFor(server!));
      final b = await api.brief();
      expect((b.greeting, b.summary), ('Good morning', 'Nothing is due.'));
      final r = await api.createReminder('call Mum tomorrow at 9am');
      expect((r.id, r.text, r.state), ('rem_ab12', 'call Mum', 'upcoming'));
      await api.doneReminder('rem_ab12');
      await api.snoozeReminder('rem_ab12', 10);
      await api.deleteReminder('rem_ab12');
      expect([for (final s in server!.seen) '${s.method} ${s.path}'], [
        'GET /api/brief',
        'POST /api/reminders',
        'POST /api/reminders/rem_ab12/done',
        'POST /api/reminders/rem_ab12/snooze',
        'DELETE /api/reminders/rem_ab12',
      ]);
      expect(jsonDecode(server!.seen[1].body), {'text': 'call Mum tomorrow at 9am'});
      expect(jsonDecode(server!.seen[3].body), {'minutes': 10});
      expect(server!.seen.every((s) => s.authorization == 'Bearer dmb_token'), isTrue);
      api.close();
    });
  });

  group('the vault', () {
    test('keeps and forgets a device; ignores a damaged record', () async {
      final v = MemoryVault();
      expect(await v.load(), isNull);
      final d = PairedDevice(host: 'h', port: 1, token: 't', fingerprint: 'a' * 64, name: 'n');
      await v.save(d);
      expect((await v.load())!.token, 't');
      await v.clear();
      expect(await v.load(), isNull);
      expect(PairedDevice.fromJson({'host': 'h', 'port': 1, 'token': 't', 'fingerprint': 'short', 'name': 'n'}), isNull);
      expect(PairedDevice.fromJson({'host': 'h', 'port': '1', 'token': 't', 'fingerprint': 'a' * 64}), isNull);
      expect(PairedDevice.fromJson('nope'), isNull);
      expect(PairedDevice.fromJson(d.toJson())!.fingerprint, 'a' * 64);
    });
  });
}
