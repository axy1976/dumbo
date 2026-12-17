import 'package:flutter/material.dart';
import 'screens/chat_screen.dart';

void main() {
  runApp(const DumboApp());
}

class DumboApp extends StatelessWidget {
  const DumboApp({super.key});

  @override
  Widget build(BuildContext context) {
    return MaterialApp(
      title: 'Dumbo',
      theme: ThemeData(
        useMaterial3: true,
        colorScheme: ColorScheme.fromSeed(
          seedColor: const Color(0xFF38BDF8),
          brightness: Brightness.dark,
        ),
      ),
      home: const ChatScreen(),
    );
  }
}
