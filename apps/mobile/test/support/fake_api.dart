import 'dart:async';

import 'package:dumbo_mobile/dumbo_client.dart';
import 'package:dumbo_mobile/models.dart';

class FakeApi implements DumboApi {
  List<ChatTurn> turns = [];
  Object? historyError;
  Object? createError;
  Brief briefValue = const Brief(greeting: 'Good morning', summary: 'Nothing is due and nothing is waiting for you.');
  Object? briefError;

  final List<String> sent = [];
  final List<String> created = [];
  final List<String> done = [];
  final List<(String, int)> snoozed = [];
  int briefCalls = 0;
  bool cancelled = false;
  bool closed = false;
  StreamController<ChatEvent>? live;

  @override
  Stream<ChatEvent> chatStream(String message) {
    sent.add(message);
    cancelled = false;
    final c = StreamController<ChatEvent>(onCancel: () => cancelled = true);
    live = c;
    return c.stream;
  }

  @override
  Future<List<ChatTurn>> history() async {
    if (historyError != null) throw historyError!;
    return turns;
  }

  @override
  Future<Brief> brief() async {
    briefCalls++;
    if (briefError != null) throw briefError!;
    return briefValue;
  }

  @override
  Future<Reminder> createReminder(String text) async {
    if (createError != null) throw createError!;
    created.add(text);
    return Reminder(id: 'rem_1', text: text, state: 'upcoming');
  }

  @override
  Future<Reminder> doneReminder(String id) async {
    done.add(id);
    briefValue = const Brief(greeting: 'Good morning', summary: 'Nothing is due and nothing is waiting for you.');
    return Reminder(id: id, text: '', state: 'done');
  }

  @override
  Future<Reminder> snoozeReminder(String id, int minutes) async {
    snoozed.add((id, minutes));
    return Reminder(id: id, text: '', state: 'upcoming');
  }

  @override
  Future<void> deleteReminder(String id) async {}

  @override
  void close() => closed = true;
}
