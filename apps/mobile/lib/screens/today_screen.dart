import 'package:flutter/material.dart';

import '../dumbo_client.dart';
import '../models.dart';

class TodayScreen extends StatefulWidget {
  final DumboApi api;
  final VoidCallback onRevoked;
  const TodayScreen({super.key, required this.api, required this.onRevoked});

  @override
  State<TodayScreen> createState() => _TodayScreenState();
}

class _TodayScreenState extends State<TodayScreen> {
  Brief? _brief;
  String? _error;

  @override
  void initState() {
    super.initState();
    _load();
  }

  Future<void> _load() async {
    try {
      final b = await widget.api.brief();
      if (mounted) {
        setState(() {
          _brief = b;
          _error = null;
        });
      }
    } on RevokedException {
      widget.onRevoked();
      if (mounted) Navigator.of(context).popUntil((r) => r.isFirst);
    } on DumboException catch (e) {
      if (mounted) setState(() => _error = e.message);
    }
  }

  Future<void> _act(Future<Object?> Function() fn) async {
    try {
      await fn();
    } on DumboException catch (e) {
      if (mounted) setState(() => _error = e.message);
    }
    await _load();
  }

  Widget _section(String title, List<Reminder> items, {required bool due}) {
    if (items.isEmpty) return const SizedBox.shrink();
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        Padding(padding: const EdgeInsets.fromLTRB(16, 16, 16, 4), child: Text(title, style: Theme.of(context).textTheme.labelLarge)),
        for (final r in items)
          Card(
            key: Key('reminder-${r.id}'),
            margin: const EdgeInsets.symmetric(horizontal: 12, vertical: 4),
            child: Padding(
              padding: const EdgeInsets.all(12),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Text(r.text),
                  Text(due ? _late(r) : r.when, style: Theme.of(context).textTheme.bodySmall),
                  if (due)
                    Wrap(spacing: 8, children: [
                      TextButton(key: Key('done-${r.id}'), onPressed: () => _act(() => widget.api.doneReminder(r.id)), child: const Text('Done')),
                      TextButton(key: Key('snooze-${r.id}'), onPressed: () => _act(() => widget.api.snoozeReminder(r.id, 10)), child: const Text('Snooze 10 min')),
                    ]),
                ],
              ),
            ),
          ),
      ],
    );
  }

  String _late(Reminder r) {
    final m = r.overdueMinutes;
    if (m < 2) return 'due now';
    if (m < 90) return '$m min ago';
    if (m < 60 * 36) return '${(m / 60).round()} h ago';
    return '${(m / 1440).round()} days ago';
  }

  @override
  Widget build(BuildContext context) {
    final b = _brief;
    return Scaffold(
      appBar: AppBar(title: const Text('Today')),
      body: RefreshIndicator(
        onRefresh: _load,
        child: ListView(
          children: [
            if (_error != null) Padding(padding: const EdgeInsets.all(16), child: Text(_error!, key: const Key('today-error'), style: TextStyle(color: Theme.of(context).colorScheme.error))),
            if (b != null) ...[
              Padding(
                padding: const EdgeInsets.all(16),
                child: Text.rich(TextSpan(children: [
                  TextSpan(text: '${b.greeting}. ', style: const TextStyle(fontWeight: FontWeight.bold)),
                  TextSpan(text: b.summary),
                ]), key: const Key('summary')),
              ),
              _section('Due now', b.due, due: true),
              _section('Later today', b.today, due: false),
              _section('Coming up', b.later, due: false),
              if (b.due.isEmpty && b.today.isEmpty && b.later.isEmpty)
                const Padding(padding: EdgeInsets.all(16), child: Text('No reminders. Ask Dumbo in the chat, like “remind me to call Mum tomorrow at 9am”.')),
            ] else if (_error == null)
              const Padding(padding: EdgeInsets.all(32), child: Center(child: CircularProgressIndicator())),
          ],
        ),
      ),
    );
  }
}
