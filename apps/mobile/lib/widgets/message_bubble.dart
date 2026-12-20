import 'package:flutter/material.dart';

class MessageBubble extends StatelessWidget {
  final String text;
  final bool isUser;
  final bool streaming;
  final bool stopped;
  final bool isError;
  final List<String> lookedAt;
  final Widget? below;

  const MessageBubble({
    super.key,
    required this.text,
    required this.isUser,
    this.streaming = false,
    this.stopped = false,
    this.isError = false,
    this.lookedAt = const [],
    this.below,
  });

  @override
  Widget build(BuildContext context) {
    final scheme = Theme.of(context).colorScheme;
    final bg = isError
        ? scheme.errorContainer
        : isUser
            ? scheme.primaryContainer
            : scheme.surfaceContainerHighest.withValues(alpha: 0.5);
    final fg = isError
        ? scheme.onErrorContainer
        : isUser
            ? scheme.onPrimaryContainer
            : scheme.onSurface;
    final faint = fg.withValues(alpha: 0.6);

    return Align(
      alignment: isUser ? Alignment.centerRight : Alignment.centerLeft,
      child: Container(
        margin: const EdgeInsets.symmetric(vertical: 4, horizontal: 8),
        constraints: BoxConstraints(maxWidth: MediaQuery.of(context).size.width * 0.82),
        padding: const EdgeInsets.symmetric(vertical: 10, horizontal: 14),
        decoration: BoxDecoration(color: bg, borderRadius: BorderRadius.circular(16)),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            if (text.isEmpty && streaming)
              Text('…', style: TextStyle(color: faint))
            else
              SelectableText(text, style: TextStyle(color: fg)),
            if (lookedAt.isNotEmpty) ...[
              const SizedBox(height: 6),
              Text('Looked at in your documents: ${lookedAt.join(', ')}', style: TextStyle(fontSize: 11, color: faint)),
            ],
            if (stopped) ...[
              const SizedBox(height: 6),
              Text('Stopped', style: TextStyle(fontSize: 11, color: faint)),
            ],
            if (below != null) ...[const SizedBox(height: 8), below!],
          ],
        ),
      ),
    );
  }
}
