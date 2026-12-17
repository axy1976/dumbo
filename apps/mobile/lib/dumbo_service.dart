import 'dart:convert';
import 'package:http/http.dart' as http;

/// Bridge between the Flutter UI and dumbo-core.
///
/// In development, this talks to a local dumbo-core HTTP server (running on
/// the desktop or on-device). In production, it can be switched to embed a
/// lightweight Python runtime or use the cloud sync API.
class DumboService {
  static const String _baseUrl = 'http://localhost:8000'; // desktop sync API

  /// Send a text message and get Dumbo's response.
  Future<DumboResponse> chat(String message) async {
    final res = await http.post(
      Uri.parse('$_baseUrl/api/chat'),
      headers: {'Content-Type': 'application/json'},
      body: jsonEncode({'message': message}),
    );

    if (res.statusCode != 200) {
      throw Exception('Dumbo chat failed: ${res.statusCode}');
    }

    final data = jsonDecode(res.body) as Map<String, dynamic>;
    return DumboResponse(
      response: data['response'] ?? '',
      emotion: EmotionState(
        valence: (data['emotion']?['valence'] ?? 0) as double,
        arousal: (data['emotion']?['arousal'] ?? 0) as double,
        dominance: (data['emotion']?['dominance'] ?? 0) as double,
      ),
      memoriesUsed: (data['memories_used'] as List?)?.length ?? 0,
      fallback: data['fallback'] ?? false,
      audioPath: data['audio_path'],
    );
  }

  /// Full voice pipeline: STT → LLM → TTS.
  Future<DumboResponse> voice(String audioPath, String outputPath) async {
    final res = await http.post(
      Uri.parse('$_baseUrl/api/voice'),
      headers: {'Content-Type': 'application/json'},
      body: jsonEncode({'audio': audioPath, 'output': outputPath}),
    );

    if (res.statusCode != 200) {
      throw Exception('Dumbo voice failed: ${res.statusCode}');
    }

    final data = jsonDecode(res.body) as Map<String, dynamic>;
    return DumboResponse(
      response: data['response'] ?? '',
      emotion: EmotionState(
        valence: (data['emotion']?['valence'] ?? 0) as double,
        arousal: (data['emotion']?['arousal'] ?? 0) as double,
        dominance: (data['emotion']?['dominance'] ?? 0) as double,
      ),
      memoriesUsed: (data['memories_used'] as List?)?.length ?? 0,
      fallback: data['fallback'] ?? false,
      audioPath: data['audio_path'],
    );
  }

  /// Get Dumbo configuration.
  Future<DumboConfig> config() async {
    final res = await http.get(Uri.parse('$_baseUrl/api/config'));

    if (res.statusCode != 200) {
      throw Exception('Dumbo config failed: ${res.statusCode}');
    }

    final data = jsonDecode(res.body) as Map<String, dynamic>;
    return DumboConfig(
      provider: data['provider'] ?? 'mock',
      memoryDb: data['memory_db'] ?? '',
      emotions: data['emotions'] ?? false,
      sttProvider: data['stt_provider'] ?? 'mock',
      ttsProvider: data['tts_provider'] ?? 'mock',
      referenceVoice: data['reference_voice'],
    );
  }
}

class DumboResponse {
  final String response;
  final EmotionState emotion;
  final int memoriesUsed;
  final bool fallback;
  final String? audioPath;

  DumboResponse({
    required this.response,
    required this.emotion,
    required this.memoriesUsed,
    required this.fallback,
    this.audioPath,
  });
}

class EmotionState {
  final double valence;
  final double arousal;
  final double dominance;

  EmotionState({
    required this.valence,
    required this.arousal,
    required this.dominance,
  });

  String moodIcon() {
    if (valence > 0.3) return '😊';
    if (valence < -0.3) return '😔';
    return '😐';
  }
}

class DumboConfig {
  final String provider;
  final String memoryDb;
  final bool emotions;
  final String sttProvider;
  final String ttsProvider;
  final String? referenceVoice;

  DumboConfig({
    required this.provider,
    required this.memoryDb,
    required this.emotions,
    required this.sttProvider,
    required this.ttsProvider,
    this.referenceVoice,
  });
}
