/// A one-tap thing Dumbo offers *after* reading the message (written by code, not the model).
/// Nothing happens until the person taps.
class ChatSuggestion {
  final String kind;
  final String sentence;
  final String text;
  final String display;
  const ChatSuggestion({required this.kind, required this.sentence, required this.text, required this.display});

  static ChatSuggestion? fromJson(Object? j) {
    if (j is! Map || j['kind'] is! String) return null;
    return ChatSuggestion(
      kind: j['kind'] as String,
      sentence: '${j['sentence'] ?? ''}',
      text: '${j['text'] ?? ''}',
      display: '${j['display'] ?? ''}',
    );
  }
}

class ChatReply {
  final String response;
  final bool fallback;
  final List<String> lookedAt; // file names of documents quoted to the model
  final ChatSuggestion? suggestion;
  const ChatReply({required this.response, this.fallback = false, this.lookedAt = const [], this.suggestion});

  factory ChatReply.fromJson(Map<String, dynamic> j) {
    final files = <String>[];
    final src = j['sources'];
    if (src is List) {
      for (final s in src) {
        if (s is Map && s['file'] is String && !files.contains(s['file'])) files.add(s['file'] as String);
      }
    }
    return ChatReply(
      response: '${j['response'] ?? ''}',
      fallback: j['fallback'] == true,
      lookedAt: files,
      suggestion: ChatSuggestion.fromJson(j['suggestion']),
    );
  }
}

sealed class ChatEvent {
  const ChatEvent();
}

class TokenEvent extends ChatEvent {
  final String text;
  const TokenEvent(this.text);
}

class DoneEvent extends ChatEvent {
  final ChatReply reply;
  const DoneEvent(this.reply);
}

class ChatTurn {
  final String role; // 'user' | 'assistant'
  final String content;
  const ChatTurn(this.role, this.content);
}

class Reminder {
  final String id;
  final String text;
  final String state; // upcoming | due | done
  final String? repeat;
  final String when;
  final int overdueMinutes;
  const Reminder({
    required this.id,
    required this.text,
    required this.state,
    this.repeat,
    this.when = '',
    this.overdueMinutes = 0,
  });

  factory Reminder.fromJson(Map<String, dynamic> j) => Reminder(
        id: '${j['id']}',
        text: '${j['text']}',
        state: '${j['state']}',
        repeat: j['repeat'] as String?,
        when: '${j['when'] ?? ''}',
        overdueMinutes: (j['overdue_minutes'] as num?)?.toInt() ?? 0,
      );
}

class Brief {
  final String greeting;
  final String summary;
  final List<Reminder> due;
  final List<Reminder> today;
  final List<Reminder> later;
  const Brief({
    required this.greeting,
    required this.summary,
    this.due = const [],
    this.today = const [],
    this.later = const [],
  });

  factory Brief.fromJson(Map<String, dynamic> j) {
    List<Reminder> list(Object? v) =>
        v is List ? [for (final r in v) if (r is Map<String, dynamic>) Reminder.fromJson(r)] : const [];
    return Brief(
      greeting: '${j['greeting'] ?? ''}',
      summary: '${j['summary'] ?? ''}',
      due: list(j['due']),
      today: list(j['today']),
      later: list(j['later']),
    );
  }
}
