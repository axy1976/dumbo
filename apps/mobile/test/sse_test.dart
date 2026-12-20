import 'dart:async';
import 'dart:convert';

import 'package:dumbo_mobile/sse.dart';
import 'package:flutter_test/flutter_test.dart';

Stream<List<int>> chunks(List<List<int>> parts) => Stream.fromIterable(parts);
Future<List<(String, String)>> run(Stream<List<int>> s) async => [await for (final e in parseSse(s)) (e.event, e.data)];

void main() {
  test('reads events the way the sidecar writes them', () async {
    const body = 'event: token\ndata: {"t": "Hel"}\n\nevent: token\ndata: {"t": "lo"}\n\nevent: done\ndata: {"response": "Hello"}\n\n';
    expect(await run(chunks([utf8.encode(body)])), [
      ('token', '{"t": "Hel"}'),
      ('token', '{"t": "lo"}'),
      ('done', '{"response": "Hello"}'),
    ]);
  });

  test('a chunk may end anywhere: mid-line, mid-field, between the blank lines', () async {
    final bytes = utf8.encode('event: token\ndata: {"t": "a"}\n\nevent: done\ndata: {}\n\n');
    for (var cut = 1; cut < bytes.length; cut++) {
      expect(await run(chunks([bytes.sublist(0, cut), bytes.sublist(cut)])), [('token', '{"t": "a"}'), ('done', '{}')], reason: 'cut at $cut');
    }
    expect(await run(chunks([for (final b in bytes) [b]])), hasLength(2)); // one byte at a time
  });

  test('a multi-byte character split across chunks survives', () async {
    final bytes = utf8.encode('event: token\ndata: {"t": "café ✓ 😀"}\n\n');
    for (var cut = 1; cut < bytes.length; cut++) {
      final got = await run(chunks([bytes.sublist(0, cut), bytes.sublist(cut)]));
      expect(got.single.$2, '{"t": "café ✓ 😀"}', reason: 'cut at $cut');
    }
  });

  test('CRLF line endings work', () async {
    expect(await run(chunks([utf8.encode('event: a\r\ndata: 1\r\n\r\nevent: b\r\ndata: 2\r\n\r\n')])), [('a', '1'), ('b', '2')]);
  });

  test('several data lines are joined with a newline', () async {
    expect(await run(chunks([utf8.encode('event: x\ndata: one\ndata: two\n\n')])), [('x', 'one\ntwo')]);
  });

  test('comments and unknown fields are ignored; no event name means "message"', () async {
    expect(await run(chunks([utf8.encode(': keep-alive\nid: 7\nretry: 1000\ndata: hi\n\n: ping\n\n')])), [('message', 'hi')]);
  });

  test('one optional space after the colon is dropped, no more', () async {
    expect(await run(chunks([utf8.encode('data:  two spaces\n\ndata:none\n\n')])), [('message', ' two spaces'), ('message', 'none')]);
  });

  test('an event cut off before its blank line is discarded', () async {
    expect(await run(chunks([utf8.encode('event: token\ndata: {"t": "a"}\n\nevent: done\ndata: {"respo')])), [('token', '{"t": "a"}')]);
  });

  test('an event with a name but no data is not delivered', () async {
    expect(await run(chunks([utf8.encode('event: lonely\n\nevent: real\ndata: 1\n\n')])), [('real', '1')]);
  });

  test('an empty stream is just empty, and a stream error comes through', () async {
    expect(await run(chunks([])), isEmpty);
    final c = StreamController<List<int>>();
    c.add(utf8.encode('event: a\ndata: 1\n\n'));
    c.addError(StateError('boom'));
    await expectLater(run(c.stream), throwsStateError);
  });
}
