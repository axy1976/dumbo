import 'dart:async';
import 'dart:convert';

/// One server-sent event: `event: name` + `data: …`.
class SseEvent {
  final String event;
  final String data;
  const SseEvent(this.event, this.data);

  @override
  String toString() => 'SseEvent($event, $data)';
}

/// Parses a byte stream of server-sent events.
///
/// Handles chunks that end anywhere (mid-line, mid-character), `\n` and `\r\n`, comment lines
/// (`: …`), several `data:` lines per event, and ignores fields it doesn't know. An event the
/// connection dropped before its blank line is discarded, as the SSE spec says.
Stream<SseEvent> parseSse(Stream<List<int>> bytes) async* {
  var buffer = '';
  String? event;
  final data = <String>[];
  await for (final chunk in utf8.decoder.bind(bytes)) {
    buffer += chunk;
    while (true) {
      final nl = buffer.indexOf('\n');
      if (nl < 0) break;
      var line = buffer.substring(0, nl);
      buffer = buffer.substring(nl + 1);
      if (line.endsWith('\r')) line = line.substring(0, line.length - 1);
      if (line.isEmpty) {
        if (data.isNotEmpty) yield SseEvent(event ?? 'message', data.join('\n'));
        event = null;
        data.clear();
        continue;
      }
      if (line.startsWith(':')) continue;
      final colon = line.indexOf(':');
      final field = colon < 0 ? line : line.substring(0, colon);
      var value = colon < 0 ? '' : line.substring(colon + 1);
      if (value.startsWith(' ')) value = value.substring(1);
      if (field == 'event') {
        event = value;
      } else if (field == 'data') {
        data.add(value);
      }
    }
  }
}
