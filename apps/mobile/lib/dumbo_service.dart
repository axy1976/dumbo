import 'dart:convert';
import 'dart:io';
import 'package:http/http.dart' as http;

/// Bridge between the Flutter UI and dumbo-core.
///
/// Dumbo connects to a local Python sidecar (HTTP) running on the desktop or
/// on-device. The sidecar exposes /api/{chat,voice,autonomous,config,models}.
///
/// Security: The sidecar binds to 127.0.0.1 only (localhost). Never expose it
/// on 0.0.0.0 — anyone on the same Wi-Fi could access your local AI.
///
/// On a real mobile device, `localhost` won't reach the desktop. Use the
/// computer's local IP (e.g., 192.168.1.50) instead.
class DumboService {
  static String _baseUrl = 'http://127.0.0.1:8765';
  static final http.Client _client = http.Client();
  static bool _sidecarAlive = false;
  static DateTime? _lastHealthCheck;

  /// Set the base URL (use this for real device testing with computer's IP).
  static void setBaseUrl(String url) {
    _baseUrl = url.replaceAll(RegExp(r'/+$'), ''); // strip trailing slash
  }

  /// Get Dumbo configuration.
  Future<DumboConfig> config() async {
    await _ensureSidecarAlive();
    final res = await _client.get(
      Uri.parse('$_baseUrl/api/config'),
    ).timeout(const Duration(seconds: 10));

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
      kokoroVoice: data['kokoro_voice'],
    );
  }

  /// List recommended models.
  Future<List<ModelInfo>> models() async {
    await _ensureSidecarAlive();
    final res = await _client.get(
      Uri.parse('$_baseUrl/api/models'),
    ).timeout(const Duration(seconds: 10));

    if (res.statusCode != 200) {
      throw Exception('Dumbo models failed: ${res.statusCode}');
    }

    final List<dynamic> data = jsonDecode(res.body);
    return data.map((e) => ModelInfo.fromJson(e as Map<String, dynamic>)).toList();
  }

  /// Send a text message and get Dumbo's response.
  Future<DumboResponse> chat(String message) async {
    await _ensureSidecarAlive();
    final res = await _client.post(
      Uri.parse('$_baseUrl/api/chat'),
      headers: {'Content-Type': 'application/json'},
      body: jsonEncode({'message': message}),
    ).timeout(const Duration(seconds: 120));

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
    await _ensureSidecarAlive();
    final res = await _client.post(
      Uri.parse('$_baseUrl/api/voice'),
      headers: {'Content-Type': 'application/json'},
      body: jsonEncode({'audio': audioPath, 'output': outputPath}),
    ).timeout(const Duration(seconds: 120));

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

  /// Execute an autonomous task goal on the user's behalf.
  Future<AutonomousResult> autonomous({
    required String goal,
    bool confirmed = false,
    bool explicitApproval = false,
    bool dryRun = false,
  }) async {
    await _ensureSidecarAlive();
    final res = await _client.post(
      Uri.parse('$_baseUrl/api/autonomous'),
      headers: {'Content-Type': 'application/json'},
      body: jsonEncode({
        'goal': goal,
        'confirmed': confirmed,
        'explicit_approval': explicitApproval,
        'dry_run': dryRun,
      }),
    ).timeout(const Duration(seconds: 120));

    if (res.statusCode != 200) {
      throw Exception('Dumbo autonomous failed: ${res.statusCode}');
    }

    final data = jsonDecode(res.body) as Map<String, dynamic>;
    return AutonomousResult(
      success: data['success'] ?? false,
      stepsCompleted: (data['steps_completed'] as List?)
          ?.map((e) => e as String)
          .toList() ?? [],
      stepsFailed: (data['steps_failed'] as List?)
          ?.map((e) => e as String)
          .toList() ?? [],
      summary: data['summary'] ?? '',
      timestamp: data['timestamp'] ?? '',
      error: data['error'],
    );
  }

  /// Synthesize text to speech using your custom voice.
  Future<TtsResult> speak({
    required String text,
    String? provider,
    String? voice,
  }) async {
    await _ensureSidecarAlive();
    final res = await _client.post(
      Uri.parse('$_baseUrl/api/speak'),
      headers: {'Content-Type': 'application/json'},
      body: jsonEncode({
        'text': text,
        'provider': provider,
        'voice': voice,
      }),
    ).timeout(const Duration(seconds: 120));

    if (res.statusCode != 200) {
      throw Exception('Dumbo speak failed: ${res.statusCode}');
    }

    final data = jsonDecode(res.body) as Map<String, dynamic>;
    return TtsResult(
      audioPath: data['audio_path'],
      provider: data['provider'] ?? 'mock',
      durationSeconds: data['duration_seconds']?.toDouble(),
      fallback: data['fallback'] ?? false,
    );
  }

  // ── Sidecar lifecycle management ─────────────────────────────────────

  /// Ensure the sidecar is alive before making requests.
  /// Uses reciprocal heartbeat: Flutter polls /health, sidecar watches PPID.
  static Future<void> _ensureSidecarAlive() async {
    final now = DateTime.now();
    // Cache health check for 5 seconds
    if (_lastHealthCheck != null &&
        now.difference(_lastHealthCheck!).inSeconds < 5 &&
        _sidecarAlive) {
      return;
    }

    try {
      final res = await _client.get(
        Uri.parse('$_baseUrl/api/health'),
      ).timeout(const Duration(seconds: 3));

      _sidecarAlive = res.statusCode == 200;
      _lastHealthCheck = now;

      if (!_sidecarAlive) {
        throw Exception('Dumbo sidecar not responding');
      }
    } catch (e) {
      _sidecarAlive = false;
      _lastHealthCheck = now;
      rethrow;
    }
  }

  /// Check if the sidecar is currently reachable.
  static bool get isAlive => _sidecarAlive;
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
  final String? kokoroVoice;

  DumboConfig({
    required this.provider,
    required this.memoryDb,
    required this.emotions,
    required this.sttProvider,
    required this.ttsProvider,
    this.referenceVoice,
    this.kokoroVoice,
  });
}

class ModelInfo {
  final String name;
  final int sizeMb;
  final int ramMinGb;
  final String license;
  final String note;

  ModelInfo({
    required this.name,
    required this.sizeMb,
    required this.ramMinGb,
    required this.license,
    required this.note,
  });

  factory ModelInfo.fromJson(Map<String, dynamic> json) {
    return ModelInfo(
      name: json['name'] ?? '',
      sizeMb: json['size_mb'] ?? 0,
      ramMinGb: json['ram_min_gb'] ?? 0,
      license: json['license'] ?? '',
      note: json['note'] ?? '',
    );
  }
}

/// Result of an autonomous task execution.
class AutonomousResult {
  final bool success;
  final List<String> stepsCompleted;
  final List<String> stepsFailed;
  final String summary;
  final String timestamp;
  final String? error;

  AutonomousResult({
    required this.success,
    required this.stepsCompleted,
    required this.stepsFailed,
    required this.summary,
    required this.timestamp,
    this.error,
  });
}

/// TTS synthesis result.
class TtsResult {
  final String? audioPath;
  final String provider;
  final double? durationSeconds;
  final bool fallback;

  TtsResult({
    this.audioPath,
    required this.provider,
    this.durationSeconds,
    required this.fallback,
  });
}
