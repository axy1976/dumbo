import 'dart:async';

import 'package:dumbo_mobile/dumbo_client.dart';
import 'package:dumbo_mobile/main.dart';
import 'package:dumbo_mobile/models.dart';
import 'package:dumbo_mobile/pairing.dart';
import 'package:dumbo_mobile/screens/chat_screen.dart';
import 'package:dumbo_mobile/screens/pair_screen.dart';
import 'package:dumbo_mobile/screens/today_screen.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';

import 'support/fake_api.dart';

Future<void> openChat(WidgetTester t, FakeApi api, {VoidCallback? onForget, VoidCallback? onRevoked}) async {
  await t.pumpWidget(MaterialApp(home: ChatScreen(api: api, onForget: onForget ?? () {}, onRevoked: onRevoked ?? () {})));
  await t.pumpAndSettle();
}

Future<void> say(WidgetTester t, String text) async {
  await t.enterText(find.byKey(const Key('input')), text);
  await t.tap(find.byKey(const Key('send')));
  await t.pump();
}

const reply = ChatReply(response: 'Hello there');

/// A vault whose secure storage can be made to refuse, like a Keychain without its entitlement.
class FailingVault implements DeviceVault {
  final MemoryVault inner = MemoryVault();
  VaultException? loadError, saveError, clearError;
  int loads = 0;

  @override
  Future<PairedDevice?> load() async {
    loads++;
    final e = loadError;
    if (e != null) throw e;
    return inner.load();
  }

  @override
  Future<void> save(PairedDevice device) async {
    final e = saveError;
    if (e != null) throw e;
    return inner.save(device);
  }

  @override
  Future<void> clear() async {
    final e = clearError;
    if (e != null) throw e;
    return inner.clear();
  }
}

void main() {
  group('chat', () {
    testWidgets('earlier conversation is shown when it opens', (t) async {
      final api = FakeApi()..turns = [const ChatTurn('user', 'hi'), const ChatTurn('assistant', 'hello')];
      await openChat(t, api);
      expect(find.text('hi'), findsOneWidget);
      expect(find.text('hello'), findsOneWidget);
      expect(find.text('Connected'), findsOneWidget);
    });

    testWidgets('words appear as they arrive, Stop replaces Send meanwhile, and the final reply wins', (t) async {
      final api = FakeApi();
      await openChat(t, api);
      await say(t, 'say hello');
      expect(api.sent, ['say hello']);
      expect(find.byKey(const Key('stop')), findsOneWidget);
      expect(find.byKey(const Key('send')), findsNothing);
      expect(tester(t).widget<TextField>(find.byKey(const Key('input'))).enabled, isFalse);

      api.live!.add(const TokenEvent('Hel'));
      await t.pump();
      expect(find.text('Hel'), findsOneWidget);
      api.live!.add(const TokenEvent('lo'));
      await t.pump();
      expect(find.text('Hello'), findsOneWidget);

      api.live!.add(const DoneEvent(reply));
      await api.live!.close();
      await t.pumpAndSettle();
      expect(find.text('Hello there'), findsOneWidget);
      expect(find.text('Hello'), findsNothing);
      expect(find.byKey(const Key('send')), findsOneWidget);
      expect(find.byKey(const Key('stop')), findsNothing);
      expect(tester(t).widget<TextField>(find.byKey(const Key('input'))).enabled, isTrue);
    });

    testWidgets('Stop ends the stream, keeps what arrived and says so', (t) async {
      final api = FakeApi();
      await openChat(t, api);
      await say(t, 'tell me a long story');
      api.live!.add(const TokenEvent('Once upon'));
      await t.pump();
      await t.tap(find.byKey(const Key('stop')));
      await t.pump();
      expect(api.cancelled, isTrue);
      expect(find.text('Once upon'), findsOneWidget);
      expect(find.text('Stopped'), findsOneWidget);
      expect(find.byKey(const Key('send')), findsOneWidget);
    });

    testWidgets('an error before any word is shown as an error', (t) async {
      final api = FakeApi();
      await openChat(t, api);
      await say(t, 'hi');
      api.live!.addError(const DumboException("Can't reach your computer."));
      await t.pumpAndSettle();
      expect(find.text("Can't reach your computer."), findsOneWidget);
      expect(find.byKey(const Key('send')), findsOneWidget);
    });

    testWidgets('an error after some words keeps them', (t) async {
      final api = FakeApi();
      await openChat(t, api);
      await say(t, 'hi');
      api.live!.add(const TokenEvent('Half an ans'));
      await t.pump();
      api.live!.addError(const DumboException('The connection dropped.'));
      await t.pumpAndSettle();
      expect(find.text('Half an ans'), findsOneWidget);
      expect(find.text('Stopped'), findsOneWidget);
    });

    testWidgets('empty messages are not sent, and nothing is sent while a reply is coming', (t) async {
      final api = FakeApi();
      await openChat(t, api);
      await t.enterText(find.byKey(const Key('input')), '   ');
      await t.tap(find.byKey(const Key('send')));
      await t.pump();
      expect(api.sent, isEmpty);
      await say(t, 'first');
      expect(find.byKey(const Key('send')), findsNothing); // no way to send a second one
      expect(api.sent, ['first']);
    });

    testWidgets('documents Dumbo looked at are named', (t) async {
      final api = FakeApi();
      await openChat(t, api);
      await say(t, 'when is the launch?');
      api.live!.add(const DoneEvent(ChatReply(response: '14 March.', lookedAt: ['notes/launch.md', 'budget.md'])));
      await api.live!.close();
      await t.pumpAndSettle();
      expect(find.text('Looked at in your documents: notes/launch.md, budget.md'), findsOneWidget);
    });

    testWidgets('a removed phone is sent back to pairing — from history and from a stream', (t) async {
      var revoked = 0;
      final api = FakeApi()..historyError = const RevokedException();
      await openChat(t, api, onRevoked: () => revoked++);
      expect(revoked, 1);

      final api2 = FakeApi();
      await openChat(t, api2, onRevoked: () => revoked++);
      await say(t, 'hi');
      api2.live!.addError(const RevokedException());
      await t.pumpAndSettle();
      expect(revoked, 2);
    });

    testWidgets('an unreachable computer is said plainly in the header', (t) async {
      final api = FakeApi()..historyError = const DumboException("Can't reach your computer.");
      await openChat(t, api);
      expect(find.text("Can't reach your computer."), findsOneWidget);
    });

    testWidgets('"Forget this computer" is in the menu', (t) async {
      var forgot = 0;
      await openChat(t, FakeApi(), onForget: () => forgot++);
      await t.tap(find.byKey(const Key('menu')));
      await t.pumpAndSettle();
      await t.tap(find.text('Forget this computer'));
      await t.pumpAndSettle();
      expect(forgot, 1);
    });

    testWidgets('leaving the screen hangs up on the computer', (t) async {
      final api = FakeApi();
      await openChat(t, api);
      await say(t, 'hi');
      await t.pumpWidget(const SizedBox());
      expect(api.cancelled, isTrue);
      expect(api.closed, isTrue);
    });
  });

  group('the reminder offer', () {
    const offer = ChatSuggestion(kind: 'reminder', sentence: 'call Mum tomorrow at 9am', text: 'call Mum', display: 'Tomorrow, 9:00 AM');
    Future<FakeApi> withOffer(WidgetTester t, {Object? createError}) async {
      final api = FakeApi()..createError = createError;
      await openChat(t, api);
      await say(t, 'remind me to call Mum tomorrow at 9am');
      api.live!.add(const DoneEvent(ChatReply(response: 'I can set that reminder: “call Mum” — Tomorrow, 9:00 AM. Nothing is saved until you confirm.', suggestion: offer)));
      await api.live!.close();
      await t.pumpAndSettle();
      return api;
    }

    testWidgets('shows exactly what would be saved and saves nothing until tapped', (t) async {
      final api = await withOffer(t);
      expect(find.byKey(const Key('offer')), findsOneWidget);
      expect(find.text('call Mum'), findsOneWidget);
      expect(find.text('Tomorrow, 9:00 AM'), findsOneWidget);
      expect(api.created, isEmpty);
      await t.tap(find.byKey(const Key('offer-set')));
      await t.pumpAndSettle();
      expect(api.created, ['call Mum tomorrow at 9am']); // the sentence the computer's own parser produced
      expect(find.byKey(const Key('offer-done')), findsOneWidget);
      expect(find.byKey(const Key('offer-set')), findsNothing);
    });

    testWidgets('a refusal is shown and the button stays', (t) async {
      await withOffer(t, createError: const DumboException('You already have 200 reminders.'));
      await t.tap(find.byKey(const Key('offer-set')));
      await t.pumpAndSettle();
      expect(find.text('You already have 200 reminders.'), findsOneWidget);
      expect(find.byKey(const Key('offer-set')), findsOneWidget);
    });

    testWidgets('only a reminder suggestion gets a card', (t) async {
      final api = FakeApi();
      await openChat(t, api);
      await say(t, 'hi');
      api.live!.add(const DoneEvent(ChatReply(response: 'Hello', suggestion: ChatSuggestion(kind: 'something-else', sentence: 'x', text: 'x', display: 'x'))));
      await api.live!.close();
      await t.pumpAndSettle();
      expect(find.byKey(const Key('offer')), findsNothing);
    });
  });

  group('today', () {
    Reminder due(String id, String text, {int late = 25}) => Reminder(id: id, text: text, state: 'due', overdueMinutes: late);
    Future<FakeApi> openToday(WidgetTester t, {Brief? brief, VoidCallback? onRevoked}) async {
      final api = FakeApi();
      if (brief != null) api.briefValue = brief;
      await t.pumpWidget(const SizedBox()); // a fresh screen each time (otherwise the old State is reused)
      await t.pumpWidget(MaterialApp(home: TodayScreen(api: api, onRevoked: onRevoked ?? () {})));
      await t.pumpAndSettle();
      return api;
    }

    testWidgets('greeting, summary and the three lists', (t) async {
      await openToday(t, brief: Brief(
        greeting: 'Good evening',
        summary: '1 reminder is due now.',
        due: [due('rem_1', 'call Mum')],
        today: const [Reminder(id: 'rem_2', text: 'water the plants', state: 'upcoming', when: 'Today, 8:00 PM')],
        later: const [Reminder(id: 'rem_3', text: 'stretch', state: 'upcoming', when: 'Tomorrow, 7:00 AM')],
      ));
      expect(find.textContaining('Good evening. 1 reminder is due now.', findRichText: true), findsOneWidget);
      expect(find.text('Due now'), findsOneWidget);
      expect(find.text('25 min ago'), findsOneWidget);
      expect(find.text('Later today'), findsOneWidget);
      expect(find.text('Today, 8:00 PM'), findsOneWidget);
      expect(find.text('Coming up'), findsOneWidget);
      expect(find.text('Tomorrow, 7:00 AM'), findsOneWidget);
    });

    testWidgets('Done goes to the computer and the list refreshes', (t) async {
      final api = await openToday(t, brief: Brief(greeting: 'Hi', summary: 's', due: [due('rem_1', 'call Mum'), due('rem_9', 'feed the cat')]));
      final before = api.briefCalls;
      await t.tap(find.byKey(const Key('done-rem_1')));
      await t.pumpAndSettle();
      expect(api.done, ['rem_1']);
      expect(api.briefCalls, greaterThan(before));
      expect(find.text('call Mum'), findsNothing); // the refreshed brief no longer lists it
    });

    testWidgets('Snooze asks for ten minutes', (t) async {
      final api = await openToday(t, brief: Brief(greeting: 'Hi', summary: 's', due: [due('rem_9', 'feed the cat')]));
      await t.tap(find.byKey(const Key('snooze-rem_9')));
      await t.pumpAndSettle();
      expect(api.snoozed, [('rem_9', 10)]);
    });

    testWidgets('how late a due reminder is reads naturally', (t) async {
      await openToday(t, brief: Brief(greeting: 'Hi', summary: 's', due: [
        due('rem_a', 'a', late: 0), due('rem_b', 'b', late: 1), due('rem_c', 'c', late: 2), due('rem_d', 'd', late: 89),
        due('rem_e', 'e', late: 90), due('rem_f', 'f', late: 180), due('rem_g', 'g', late: 60 * 36), due('rem_h', 'h', late: 3000 + 60 * 36),
      ]));
      for (final want in ['due now', '2 min ago', '89 min ago', '2 h ago', '3 h ago', '2 days ago']) {
        expect(find.text(want), findsWidgets, reason: want);
      }
      expect(find.text('due now'), findsNWidgets(2)); // 0 and 1 minute
      expect(find.text('1 min ago'), findsNothing);
    });

    testWidgets('an empty day says how to add one', (t) async {
      await openToday(t);
      expect(find.textContaining('No reminders'), findsOneWidget);
    });

    testWidgets('a failure is shown; a removed phone goes back to pairing', (t) async {
      final api = FakeApi()..briefError = const DumboException("Can't reach your computer.");
      await t.pumpWidget(MaterialApp(home: TodayScreen(api: api, onRevoked: () {})));
      await t.pumpAndSettle();
      expect(find.byKey(const Key('today-error')), findsOneWidget);

      var revoked = 0;
      final api2 = FakeApi()..briefError = const RevokedException();
      await t.pumpWidget(const SizedBox());
      await t.pumpWidget(MaterialApp(home: TodayScreen(api: api2, onRevoked: () => revoked++)));
      await t.pump(); // (not settle: the spinner keeps running until the gate swaps the screen)
      await t.pump();
      expect(revoked, 1);
    });
  });

  group('pairing screen', () {
    late List<({String host, int port, PairingCode code, String name})> calls;
    Future<PairedDevice> fakePair({required String host, required int port, required PairingCode code, String deviceName = ''}) async {
      calls.add((host: host, port: port, code: code, name: deviceName));
      return PairedDevice(host: host, port: port, token: 'dmb_t', fingerprint: 'a' * 64, name: deviceName);
    }

    setUp(() => calls = []);

    Future<void> fill(WidgetTester t, {String address = '192.168.1.5:8766', String code = 'ABCD-2345-5VYV-YVNJ', String? name}) async {
      await t.enterText(find.byKey(const Key('address')), address);
      await t.enterText(find.byKey(const Key('code')), code);
      if (name != null) await t.enterText(find.byKey(const Key('name')), name);
    }

    testWidgets('a good address and code are parsed and handed over', (t) async {
      PairedDevice? got;
      await t.pumpWidget(MaterialApp(home: PairScreen(pair: fakePair, onPaired: (d) => got = d)));
      await fill(t, name: 'Sam’s phone');
      await t.tap(find.byKey(const Key('pair')));
      await t.pumpAndSettle();
      expect(calls.single.host, '192.168.1.5');
      expect(calls.single.port, 8766);
      expect((calls.single.code.secret, calls.single.code.pin), ('ABCD2345', '5VYVYVNJ'));
      expect(calls.single.name, 'Sam’s phone');
      expect(got!.token, 'dmb_t');
    });

    testWidgets('mistakes are explained before anything is sent', (t) async {
      await t.pumpWidget(MaterialApp(home: PairScreen(pair: fakePair, onPaired: (_) {})));
      await fill(t, address: 'not an address');
      await t.tap(find.byKey(const Key('pair')));
      await t.pump();
      expect(find.textContaining("address doesn't look right"), findsOneWidget);
      await fill(t, code: 'ABCD-2345');
      await t.tap(find.byKey(const Key('pair')));
      await t.pump();
      expect(find.textContaining('16 letters and numbers'), findsOneWidget);
      expect(calls, isEmpty);
    });

    testWidgets('the computer’s refusal is shown, and the person can try again', (t) async {
      Future<PairedDevice> refuse({required String host, required int port, required PairingCode code, String deviceName = ''}) async =>
          throw const DumboException("That code didn't work. Make a new one on the computer.");
      await t.pumpWidget(MaterialApp(home: PairScreen(pair: refuse, onPaired: (_) {})));
      await fill(t);
      await t.tap(find.byKey(const Key('pair')));
      await t.pumpAndSettle();
      expect(find.textContaining('Make a new one'), findsOneWidget);
      expect(tester(t).widget<FilledButton>(find.byKey(const Key('pair'))).onPressed, isNotNull);
    });

    testWidgets('while pairing the button is off, so a code is not spent twice', (t) async {
      final c = Completer<PairedDevice>();
      Future<PairedDevice> slow({required String host, required int port, required PairingCode code, String deviceName = ''}) => c.future;
      await t.pumpWidget(MaterialApp(home: PairScreen(pair: slow, onPaired: (_) {})));
      await fill(t);
      await t.tap(find.byKey(const Key('pair')));
      await t.pump();
      expect(tester(t).widget<FilledButton>(find.byKey(const Key('pair'))).onPressed, isNull);
      c.complete(PairedDevice(host: 'h', port: 1, token: 't', fingerprint: 'a' * 64, name: 'n'));
      await t.pumpAndSettle();
    });

    testWidgets('a blank name falls back to "My phone"', (t) async {
      await t.pumpWidget(MaterialApp(home: PairScreen(pair: fakePair, onPaired: (_) {})));
      await fill(t, name: '   ');
      await t.tap(find.byKey(const Key('pair')));
      await t.pumpAndSettle();
      expect(calls.single.name, 'My phone');
    });
  });

  group('the gate', () {
    Future<PairedDevice> fakePair({required String host, required int port, required PairingCode code, String deviceName = ''}) async =>
        PairedDevice(host: host, port: port, token: 'dmb_new', fingerprint: 'b' * 64, name: deviceName);
    final saved = PairedDevice(host: 'h', port: 1, token: 'dmb_old', fingerprint: 'a' * 64, name: 'Mac');

    testWidgets('unpaired → pairing; after pairing the device is kept and the chat opens', (t) async {
      final vault = MemoryVault();
      final api = FakeApi();
      await t.pumpWidget(DumboApp(vault: vault, apiFor: (_) => api, pair: fakePair));
      await t.pumpAndSettle();
      expect(find.byType(PairScreen), findsOneWidget);
      await t.enterText(find.byKey(const Key('address')), '10.0.0.2:8766');
      await t.enterText(find.byKey(const Key('code')), 'ABCD-2345-5VYV-YVNJ');
      await t.tap(find.byKey(const Key('pair')));
      await t.pumpAndSettle();
      expect(find.byType(ChatScreen), findsOneWidget);
      expect((await vault.load())!.token, 'dmb_new');
    });

    testWidgets('already paired → straight to the chat', (t) async {
      final vault = MemoryVault();
      await vault.save(saved);
      await t.pumpWidget(DumboApp(vault: vault, apiFor: (_) => FakeApi(), pair: fakePair));
      await t.pumpAndSettle();
      expect(find.byType(ChatScreen), findsOneWidget);
      expect(find.byType(PairScreen), findsNothing);
    });

    testWidgets('removed on the computer → forgotten here, back to pairing with the reason', (t) async {
      final vault = MemoryVault();
      await vault.save(saved);
      final api = FakeApi()..historyError = const RevokedException();
      await t.pumpWidget(DumboApp(vault: vault, apiFor: (_) => api, pair: fakePair));
      await t.pumpAndSettle();
      expect(find.byType(PairScreen), findsOneWidget);
      expect(find.byKey(const Key('notice')), findsOneWidget);
      expect(find.textContaining('was removed on your computer'), findsOneWidget);
      expect(await vault.load(), isNull);
    });

    testWidgets('"Forget this computer" clears the pairing', (t) async {
      final vault = MemoryVault();
      await vault.save(saved);
      await t.pumpWidget(DumboApp(vault: vault, apiFor: (_) => FakeApi(), pair: fakePair));
      await t.pumpAndSettle();
      await t.tap(find.byKey(const Key('menu')));
      await t.pumpAndSettle();
      await t.tap(find.text('Forget this computer'));
      await t.pumpAndSettle();
      expect(find.byType(PairScreen), findsOneWidget);
      expect(await vault.load(), isNull);
    });

    testWidgets('secure storage that will not open is explained, with a way to try again — never a spinner', (t) async {
      final vault = FailingVault()..loadError = const VaultException("Dumbo couldn't open this phone's secure storage.", detail: '-34018: A required entitlement is not present.');
      await t.pumpWidget(DumboApp(vault: vault, apiFor: (_) => FakeApi(), pair: fakePair));
      await t.pumpAndSettle();
      expect(find.byType(CircularProgressIndicator), findsNothing);
      expect(find.byKey(const Key('vault-error')), findsOneWidget);
      expect(find.textContaining("couldn't open this phone's secure storage"), findsOneWidget);
      expect(find.byKey(const Key('vault-detail')), findsOneWidget);
      expect(find.textContaining('-34018'), findsOneWidget);
      expect(find.byType(PairScreen), findsNothing); // pairing without a place to keep the key would only make a useless phone entry

      vault.loadError = null; // …the storage recovers
      await t.tap(find.byKey(const Key('vault-retry')));
      await t.pumpAndSettle();
      expect(vault.loads, 2);
      expect(find.byKey(const Key('vault-error')), findsNothing);
      expect(find.byType(PairScreen), findsOneWidget);
    });

    testWidgets('a pairing the phone cannot keep says so, moves nowhere, and can be tried again', (t) async {
      final vault = FailingVault()..saveError = const VaultException("This phone paired, but its secure storage wouldn't keep the key.");
      await t.pumpWidget(DumboApp(vault: vault, apiFor: (_) => FakeApi(), pair: fakePair));
      await t.pumpAndSettle();
      await t.enterText(find.byKey(const Key('address')), '10.0.0.2:8766');
      await t.enterText(find.byKey(const Key('code')), 'ABCD-2345-5VYV-YVNJ');
      await t.tap(find.byKey(const Key('pair')));
      await t.pumpAndSettle();
      expect(find.byKey(const Key('pair-error')), findsOneWidget);
      expect(find.textContaining("wouldn't keep the key"), findsOneWidget);
      expect(find.byType(ChatScreen), findsNothing);
      expect(find.byType(PairScreen), findsOneWidget);
      expect(tester(t).widget<FilledButton>(find.byKey(const Key('pair'))).onPressed, isNotNull); // not stuck "busy"

      vault.saveError = null;
      await t.tap(find.byKey(const Key('pair')));
      await t.pumpAndSettle();
      expect(find.byType(ChatScreen), findsOneWidget);
      expect((await vault.inner.load())!.token, 'dmb_new');
    });

    testWidgets('"Forget this computer" that cannot clear the key does not pretend it did', (t) async {
      final vault = FailingVault();
      await vault.inner.save(saved);
      await t.pumpWidget(DumboApp(vault: vault, apiFor: (_) => FakeApi(), pair: fakePair));
      await t.pumpAndSettle();
      vault.clearError = const VaultException("Dumbo couldn't clear this phone's secure storage.");
      await t.tap(find.byKey(const Key('menu')));
      await t.pumpAndSettle();
      await t.tap(find.text('Forget this computer'));
      await t.pumpAndSettle();
      expect(find.byKey(const Key('vault-error')), findsOneWidget);
      expect(find.byType(PairScreen), findsNothing);
      expect((await vault.inner.load())!.token, 'dmb_old'); // still there, and we said so

      vault.clearError = null;
      await t.tap(find.byKey(const Key('vault-retry')));
      await t.pumpAndSettle();
      expect(find.byType(ChatScreen), findsOneWidget); // reads the still-stored pairing back
    });
  });
}

WidgetTester tester(WidgetTester t) => t;
