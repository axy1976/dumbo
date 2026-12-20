import 'dart:async';

import 'package:flutter/material.dart';

import '../dumbo_client.dart';
import '../models.dart';
import '../widgets/message_bubble.dart';
import 'today_screen.dart';

class _Msg {
  final bool isUser;
  String text;
  bool streaming;
  bool stopped = false;
  bool isError = false;
  List<String> lookedAt = const [];
  ChatSuggestion? suggestion;
  _Msg(this.text, {required this.isUser, this.streaming = false});
}

class ChatScreen extends StatefulWidget {
  final DumboApi api;
  final String computerName;
  final VoidCallback onForget;
  final VoidCallback onRevoked;

  const ChatScreen({super.key, required this.api, required this.onForget, required this.onRevoked, this.computerName = 'your computer'});

  @override
  State<ChatScreen> createState() => _ChatScreenState();
}

class _ChatScreenState extends State<ChatScreen> {
  final _controller = TextEditingController();
  final _scroll = ScrollController();
  final List<_Msg> _messages = [];
  StreamSubscription<ChatEvent>? _sub;
  bool _sending = false;
  String _status = 'Connecting…';

  @override
  void initState() {
    super.initState();
    _restore();
  }

  Future<void> _restore() async {
    try {
      final turns = await widget.api.history();
      if (!mounted) return;
      setState(() {
        _messages.addAll(turns.map((t) => _Msg(t.content, isUser: t.role == 'user')));
        _status = 'Connected';
      });
      _toEnd();
    } on RevokedException {
      widget.onRevoked();
    } on DumboException catch (e) {
      if (mounted) setState(() => _status = e.message);
    }
  }

  void _toEnd() {
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (_scroll.hasClients) _scroll.jumpTo(_scroll.position.maxScrollExtent);
    });
  }

  void _send() {
    final text = _controller.text.trim();
    if (text.isEmpty || _sending) return;
    final bubble = _Msg('', isUser: false, streaming: true);
    setState(() {
      _messages
        ..add(_Msg(text, isUser: true))
        ..add(bubble);
      _controller.clear();
      _sending = true;
    });
    _toEnd();
    _sub = widget.api.chatStream(text).listen(
      (e) {
        if (!mounted) return;
        setState(() {
          switch (e) {
            case TokenEvent(text: final piece):
              bubble.text += piece;
            case DoneEvent(reply: final r):
              bubble
                ..text = r.response
                ..lookedAt = r.lookedAt
                ..suggestion = r.suggestion
                ..streaming = false;
          }
        });
        _toEnd();
      },
      onError: (Object e) {
        if (e is RevokedException) {
          widget.onRevoked();
          return;
        }
        if (!mounted) return;
        setState(() {
          bubble.streaming = false;
          if (bubble.text.isEmpty) {
            bubble
              ..text = e is DumboException ? e.message : 'Something went wrong.'
              ..isError = true;
          } else {
            bubble.stopped = true; // keep what arrived
          }
          _sending = false;
        });
      },
      onDone: () {
        if (!mounted) return;
        setState(() {
          bubble.streaming = false;
          _sending = false;
        });
        _toEnd();
      },
      cancelOnError: true,
    );
  }

  void _stop() {
    _sub?.cancel();
    _sub = null;
    setState(() {
      if (_messages.isNotEmpty && _messages.last.streaming) {
        _messages.last
          ..streaming = false
          ..stopped = true;
      }
      _sending = false;
    });
  }

  @override
  void dispose() {
    _sub?.cancel();
    _controller.dispose();
    _scroll.dispose();
    widget.api.close();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      appBar: AppBar(
        leading: Padding(
          padding: const EdgeInsets.all(8),
          child: ClipRRect(borderRadius: BorderRadius.circular(10), child: Image.asset('assets/brand/dumbo-icon-1024.png')),
        ),
        title: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            const Text('Dumbo'),
            Text(_status, key: const Key('status'), style: Theme.of(context).textTheme.bodySmall),
          ],
        ),
        actions: [
          IconButton(
            key: const Key('today'),
            tooltip: 'Today',
            icon: const Icon(Icons.today_outlined),
            onPressed: () => Navigator.of(context).push(MaterialPageRoute<void>(
              builder: (_) => TodayScreen(api: widget.api, onRevoked: widget.onRevoked),
            )),
          ),
          PopupMenuButton<String>(
            key: const Key('menu'),
            onSelected: (v) {
              if (v == 'forget') widget.onForget();
            },
            itemBuilder: (_) => const [PopupMenuItem(value: 'forget', child: Text('Forget this computer'))],
          ),
        ],
      ),
      body: Column(
        children: [
          Expanded(
            child: ListView.builder(
              controller: _scroll,
              padding: const EdgeInsets.all(12),
              itemCount: _messages.length,
              itemBuilder: (context, i) {
                final m = _messages[i];
                return MessageBubble(
                  text: m.text,
                  isUser: m.isUser,
                  streaming: m.streaming,
                  stopped: m.stopped,
                  isError: m.isError,
                  lookedAt: m.lookedAt,
                  below: m.suggestion?.kind == 'reminder' && !m.streaming
                      ? ReminderOffer(suggestion: m.suggestion!, api: widget.api)
                      : null,
                );
              },
            ),
          ),
          _buildInput(),
        ],
      ),
    );
  }

  Widget _buildInput() {
    return SafeArea(
      child: Padding(
        padding: const EdgeInsets.all(12),
        child: Row(
          children: [
            Expanded(
              child: TextField(
                key: const Key('input'),
                controller: _controller,
                enabled: !_sending,
                textInputAction: TextInputAction.send,
                decoration: const InputDecoration(
                  hintText: 'Ask Dumbo anything…',
                  filled: true,
                  border: OutlineInputBorder(borderRadius: BorderRadius.all(Radius.circular(24))),
                ),
                onSubmitted: (_) => _send(),
              ),
            ),
            const SizedBox(width: 8),
            _sending
                ? FloatingActionButton(key: const Key('stop'), tooltip: 'Stop', onPressed: _stop, child: const Icon(Icons.stop))
                : FloatingActionButton(key: const Key('send'), tooltip: 'Send', onPressed: _send, child: const Icon(Icons.send)),
          ],
        ),
      ),
    );
  }
}

/// "Remind me…" in a reply: shows exactly what would be saved and saves it only when tapped.
class ReminderOffer extends StatefulWidget {
  final ChatSuggestion suggestion;
  final DumboApi api;
  const ReminderOffer({super.key, required this.suggestion, required this.api});

  @override
  State<ReminderOffer> createState() => _ReminderOfferState();
}

class _ReminderOfferState extends State<ReminderOffer> {
  bool _saving = false;
  bool _saved = false;
  String? _error;

  Future<void> _save() async {
    setState(() {
      _saving = true;
      _error = null;
    });
    try {
      await widget.api.createReminder(widget.suggestion.sentence);
      if (mounted) setState(() => _saved = true);
    } on DumboException catch (e) {
      if (mounted) setState(() => _error = e.message);
    } finally {
      if (mounted) setState(() => _saving = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    final s = widget.suggestion;
    return Container(
      key: const Key('offer'),
      padding: const EdgeInsets.all(10),
      decoration: BoxDecoration(
        border: Border.all(color: Theme.of(context).colorScheme.primary.withValues(alpha: 0.5)),
        borderRadius: BorderRadius.circular(12),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Text(s.text, style: const TextStyle(fontWeight: FontWeight.w600)),
          Text(s.display, style: Theme.of(context).textTheme.bodySmall),
          const SizedBox(height: 6),
          if (_saved)
            const Text('Reminder set ✓', key: Key('offer-done'))
          else
            OutlinedButton(
              key: const Key('offer-set'),
              onPressed: _saving ? null : _save,
              child: Text(_saving ? 'Setting…' : 'Set reminder'),
            ),
          if (_error != null) Text(_error!, key: const Key('offer-error'), style: TextStyle(color: Theme.of(context).colorScheme.error)),
        ],
      ),
    );
  }
}
