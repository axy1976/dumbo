import 'package:flutter/material.dart';
import '../dumbo_service.dart';
import '../widgets/message_bubble.dart';

class ChatScreen extends StatefulWidget {
  const ChatScreen({super.key});

  @override
  State<ChatScreen> createState() => _ChatScreenState();
}

class _ChatScreenState extends State<ChatScreen> {
  final DumboService _dumbo = DumboService();
  final TextEditingController _controller = TextEditingController();
  final List<Map<String, dynamic>> _messages = [];
  bool _sending = false;
  String _status = 'initializing…';
  final ScrollController _scroll = ScrollController();

  @override
  void initState() {
    super.initState();
    _loadConfig();
  }

  Future<void> _loadConfig() async {
    try {
      final cfg = await _dumbo.config();
      setState(() {
        _status = 'Dumbo ready — ${cfg.provider}';
      });
    } catch (e) {
      setState(() {
        _status = 'Dumbo core not available — start the sync API or desktop app';
      });
    }
  }

  Future<void> _send() async {
    final text = _controller.text.trim();
    if (text.isEmpty || _sending) return;

    setState(() {
      _messages.add({'text': text, 'isUser': true});
      _controller.clear();
      _sending = true;
    });

    try {
      final res = await _dumbo.chat(text);
      setState(() {
        _messages.add({
          'text': res.response,
          'isUser': false,
          'emotion': res.emotion,
          'memoriesUsed': res.memoriesUsed,
          'fallback': res.fallback,
        });
      });
    } catch (e) {
      setState(() {
        _messages.add({
          'text': 'Error: $e',
          'isUser': false,
        });
      });
    } finally {
      setState(() => _sending = false);
      _scrollToBottom();
    }
  }

  void _scrollToBottom() {
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (_scroll.hasClients) {
        _scroll.animateTo(
          _scroll.position.maxScrollExtent,
          duration: const Duration(milliseconds: 300),
          curve: Curves.easeOut,
        );
      }
    });
  }

  @override
  Widget dispose() {
    _controller.dispose();
    _scroll.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      backgroundColor: const Color(0xFF0F172A),
      appBar: AppBar(
        title: const Text('Dumbo'),
        subtitle: Text(_status),
        backgroundColor: Colors.transparent,
        elevation: 0,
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
                  text: m['text'],
                  isUser: m['isUser'] ?? false,
                  emotion: m['emotion'],
                  memoriesUsed: m['memoriesUsed'] ?? 0,
                  fallback: m['fallback'] ?? false,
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
                controller: _controller,
                enabled: !_sending,
                decoration: const InputDecoration(
                  hintText: 'Ask Dumbo anything…',
                  filled: true,
                  border: OutlineInputBorder(
                    borderRadius: BorderRadius.all(Radius.circular(24)),
                  ),
                ),
                onSubmitted: (_) => _send(),
              ),
            ),
            const SizedBox(width: 8),
            FloatingActionButton(
              onPressed: _sending ? null : _send,
              child: _sending
                  ? const SizedBox(
                      width: 20,
                      height: 20,
                      child: CircularProgressIndicator(strokeWidth: 2),
                    )
                  : const Icon(Icons.send),
            ),
          ],
        ),
      ),
    );
  }
}
