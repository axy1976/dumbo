import 'package:flutter/material.dart';
import '../dumbo_service.dart';

class MessageBubble extends StatelessWidget {
  final String text;
  final bool isUser;
  final EmotionState? emotion;
  final int memoriesUsed;
  final bool fallback;

  const MessageBubble({
    super.key,
    required this.text,
    required this.isUser,
    this.emotion,
    this.memoriesUsed = 0,
    this.fallback = false,
  });

  @override
  Widget build(BuildContext context) {
    final colorScheme = Theme.of(context).colorScheme;
    final bubbleColor = isUser
        ? colorScheme.primaryContainer
        : colorScheme.surfaceContainerHighest.withOpacity(0.5);

    return Align(
      alignment: isUser ? Alignment.centerRight : Alignment.centerLeft,
      child: Container(
        margin: const EdgeInsets.symmetric(vertical: 4, horizontal: 8),
        constraints: BoxConstraints(
          maxWidth: MediaQuery.of(context).size.width * 0.75,
        ),
        padding: const EdgeInsets.symmetric(vertical: 10, horizontal: 14),
        decoration: BoxDecoration(
          color: bubbleColor,
          borderRadius: BorderRadius.circular(16),
        ),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Text(
              text,
              style: TextStyle(
                color: isUser
                    ? colorScheme.onPrimaryContainer
                    : colorScheme.onSurface,
              ),
            ),
            if (!isUser) ...[
              const SizedBox(height: 6),
              Row(
                mainAxisSize: MainAxisSize.min,
                children: [
                  Text(
                    '${emotion?.moodIcon() ?? '🤖'} $memoriesUsed memory(s)',
                    style: TextStyle(
                      fontSize: 10,
                      color: (isUser
                              ? colorScheme.onPrimaryContainer
                              : colorScheme.onSurface)
                          .withOpacity(0.6),
                    ),
                  ),
                  if (fallback) ...[
                    const SizedBox(width: 8),
                    const Text(
                      'mock mode',
                      style: TextStyle(
                        fontSize: 10,
                        fontStyle: FontStyle.italic,
                      ),
                    ),
                  ],
                ],
              ),
            ],
          ],
        ),
      ),
    );
  }
}
