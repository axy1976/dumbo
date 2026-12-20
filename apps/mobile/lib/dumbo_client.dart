import 'dart:async';
import 'dart:convert';
import 'dart:io';

import 'package:flutter/services.dart' show PlatformException;
import 'package:flutter_secure_storage/flutter_secure_storage.dart';

import 'models.dart';
import 'pairing.dart';
import 'sse.dart';

/// Something the person can be told, as is.
class DumboException implements Exception {
  final String message;
  final int? status;
  const DumboException(this.message, {this.status});

  @override
  String toString() => message;
}

/// The computer no longer accepts this phone (it was removed there). Pair again.
class RevokedException extends DumboException {
  const RevokedException() : super('This phone was removed on your computer. Pair it again to keep chatting.', status: 401);
}

/// The certificate isn't the one that was pinned: a different machine answered.
class WrongComputerException extends DumboException {
  const WrongComputerException()
      : super("That isn't the computer this phone was paired with, so nothing was sent. "
            'If you reinstalled Dumbo or reset its phone access, pair again.');
}

/// This phone's secure storage (Keychain / Keystore) refused to open or write. [detail] says why in the
/// platform's own words (an error code and message — never the key), for someone who has to dig.
class VaultException extends DumboException {
  final String detail;
  const VaultException(super.message, {this.detail = ''});
}

/// A computer this phone has paired with: where it is, the pinned certificate, and our token.
class PairedDevice {
  final String host;
  final int port;
  final String token;
  final String fingerprint; // SHA-256 of the DER certificate, lowercase hex
  final String name;
  const PairedDevice({required this.host, required this.port, required this.token, required this.fingerprint, required this.name});

  Map<String, Object?> toJson() => {'host': host, 'port': port, 'token': token, 'fingerprint': fingerprint, 'name': name};

  static PairedDevice? fromJson(Object? j) {
    if (j is! Map) return null;
    final host = j['host'], port = j['port'], token = j['token'], fp = j['fingerprint'];
    if (host is! String || port is! int || token is! String || fp is! String) return null;
    if (!RegExp(r'^[0-9a-f]{64}$').hasMatch(fp)) return null;
    return PairedDevice(host: host, port: port, token: token, fingerprint: fp, name: '${j['name'] ?? 'Dumbo'}');
  }
}

/// Where the pairing lives between launches. The token is a credential: Keychain / Keystore.
abstract class DeviceVault {
  Future<PairedDevice?> load();
  Future<void> save(PairedDevice device);
  Future<void> clear();
}

class SecureVault implements DeviceVault {
  static const _key = 'dumbo.paired-device';
  final FlutterSecureStorage _store;
  /// The pairing key is this phone's own credential: on iOS it is kept "this device only" (so an
  /// encrypted backup restored onto another phone doesn't clone the pairing) and readable after the
  /// first unlock since boot.
  const SecureVault(
      [this._store = const FlutterSecureStorage(iOptions: IOSOptions(accessibility: KeychainAccessibility.first_unlock_this_device))]);

  /// The platform's failures (a Keychain without its entitlement, a locked or damaged Keystore) become
  /// something the screens can say plainly instead of an unhandled error and a screen that never loads.
  Future<T> _guard<T>(String message, Future<T> Function() op) async {
    try {
      return await op();
    } on PlatformException catch (e) {
      final why = [e.code, e.message].whereType<String>().where((s) => s.isNotEmpty).join(': ');
      throw VaultException(message, detail: why.length > 200 ? why.substring(0, 200) : why);
    }
  }

  @override
  Future<PairedDevice?> load() => _guard("Dumbo couldn't open this phone's secure storage, so it can't read its pairing key.", () async {
        final raw = await _store.read(key: _key);
        if (raw == null) return null;
        try {
          return PairedDevice.fromJson(jsonDecode(raw));
        } on FormatException {
          return null;
        }
      });

  @override
  Future<void> save(PairedDevice device) => _guard(
        "This phone paired, but its secure storage wouldn't keep the key. On your computer, open Phone and remove this phone, then pair again.",
        () => _store.write(key: _key, value: jsonEncode(device.toJson())),
      );

  @override
  Future<void> clear() => _guard("Dumbo couldn't clear this phone's secure storage.", () => _store.delete(key: _key));
}

class MemoryVault implements DeviceVault {
  PairedDevice? _device;
  @override
  Future<PairedDevice?> load() async => _device;
  @override
  Future<void> save(PairedDevice device) async => _device = device;
  @override
  Future<void> clear() async => _device = null;
}

/// What the screens need from the computer. The real one is [DumboClient]; tests use a fake.
abstract class DumboApi {
  Stream<ChatEvent> chatStream(String message);
  Future<List<ChatTurn>> history();
  Future<Brief> brief();
  Future<Reminder> createReminder(String text);
  Future<Reminder> doneReminder(String id);
  Future<Reminder> snoozeReminder(String id, int minutes);
  Future<void> deleteReminder(String id);
  void close();
}

bool _sameFingerprint(String a, String b) {
  if (a.length != b.length) return false;
  var diff = 0;
  for (var i = 0; i < a.length; i++) {
    diff |= a.codeUnitAt(i) ^ b.codeUnitAt(i);
  }
  return diff == 0;
}

/// An HTTP client that trusts exactly one certificate (by fingerprint) and nothing else — not the
/// system's CAs, so a certificate for the right name signed by any authority is still refused.
HttpClient pinnedHttpClient(bool Function(String fingerprintHex) accept) {
  final client = HttpClient(context: SecurityContext(withTrustedRoots: false));
  client.connectionTimeout = const Duration(seconds: 8);
  client.badCertificateCallback = (X509Certificate cert, String host, int port) => accept(fingerprintHex(cert.der));
  return client;
}

String _messageFrom(String body, int status) {
  try {
    final j = jsonDecode(body);
    if (j is Map) {
      final e = j['error'];
      if (e is Map && e['message'] is String) return e['message'] as String;
      if (j['detail'] is String) return j['detail'] as String;
    }
  } on FormatException {
    // not JSON
  }
  return switch (status) {
    429 => 'Too many attempts. Wait a minute and try again.',
    404 => "Your computer doesn't offer that to phones.",
    503 => 'Dumbo is still starting up on your computer. Try again in a moment.',
    _ => 'Your computer answered with an error ($status).',
  };
}

DumboException _friendly(Object e) {
  if (e is DumboException) return e;
  if (e is HandshakeException || e is TlsException) return const WrongComputerException();
  if (e is SocketException || e is TimeoutException || e is HttpException) {
    return const DumboException("Can't reach your computer. Is Dumbo open there, with phone access turned on, on the same network?");
  }
  return DumboException('Something went wrong: $e');
}

/// Pairs with a computer: checks it is the one whose screen showed the code, then trades the
/// secret half of the code for this phone's own token.
Future<PairedDevice> pairWithComputer({
  required String host,
  required int port,
  required PairingCode code,
  String deviceName = 'My phone',
}) async {
  String? seen;
  final client = pinnedHttpClient((fp) {
    // Before anything secret leaves the phone: is this the machine that showed the code?
    if (pinOf(fp) != code.pin) return false;
    seen = fp;
    return true;
  });
  try {
    final req = await client.postUrl(Uri(scheme: 'https', host: host, port: port, path: '/api/pair')).timeout(const Duration(seconds: 10));
    req.headers.contentType = ContentType.json;
    req.add(utf8.encode(jsonEncode({'code': code.secret, 'name': deviceName})));
    final resp = await req.close().timeout(const Duration(seconds: 15));
    final body = await utf8.decoder.bind(resp).join();
    if (resp.statusCode != 201) throw DumboException(_messageFrom(body, resp.statusCode), status: resp.statusCode);
    final j = jsonDecode(body) as Map<String, dynamic>;
    final token = j['token'];
    if (token is! String || seen == null) throw const DumboException('The computer sent something unexpected.');
    return PairedDevice(host: host, port: port, token: token, fingerprint: seen!, name: deviceName);
  } catch (e) {
    throw _friendly(e);
  } finally {
    client.close(force: true);
  }
}

class DumboClient implements DumboApi {
  final PairedDevice device;
  late final HttpClient _http = pinnedHttpClient((fp) => _sameFingerprint(fp, device.fingerprint));

  DumboClient(this.device);

  /// `/api/history?limit=100` → a Uri whose `?` is a query separator (not an escaped path character).
  Uri _uri(String pathAndQuery) {
    final q = pathAndQuery.indexOf('?');
    return Uri(
      scheme: 'https',
      host: device.host,
      port: device.port,
      path: q < 0 ? pathAndQuery : pathAndQuery.substring(0, q),
      query: q < 0 ? null : pathAndQuery.substring(q + 1),
    );
  }

  Future<(HttpClientRequest, HttpClientResponse)> _open(String method, String path, {Object? body}) async {
    try {
      final req = await _http.openUrl(method, _uri(path)).timeout(const Duration(seconds: 10));
      req.headers.set(HttpHeaders.authorizationHeader, 'Bearer ${device.token}');
      if (body != null) {
        req.headers.contentType = ContentType.json;
        req.add(utf8.encode(jsonEncode(body)));
      }
      final resp = await req.close().timeout(const Duration(seconds: 30));
      if (resp.statusCode >= 400) {
        final text = await utf8.decoder.bind(resp).join();
        if (resp.statusCode == 401) throw const RevokedException();
        throw DumboException(_messageFrom(text, resp.statusCode), status: resp.statusCode);
      }
      return (req, resp);
    } catch (e) {
      throw _friendly(e);
    }
  }

  Future<Map<String, dynamic>> _json(String method, String path, {Object? body}) async {
    final (_, resp) = await _open(method, path, body: body);
    try {
      final text = await utf8.decoder.bind(resp).join().timeout(const Duration(seconds: 120));
      final j = jsonDecode(text);
      return j is Map<String, dynamic> ? j : <String, dynamic>{};
    } catch (e) {
      throw _friendly(e);
    }
  }

  @override
  Stream<ChatEvent> chatStream(String message) async* {
    final (req, resp) = await _open('POST', '/api/chat/stream', body: {'message': message});
    var finished = false;
    try {
      await for (final e in parseSse(resp)) {
        final data = jsonDecode(e.data);
        switch (e.event) {
          case 'token':
            yield TokenEvent('${(data as Map)['t'] ?? ''}');
          case 'done':
            finished = true;
            yield DoneEvent(ChatReply.fromJson(data as Map<String, dynamic>));
            return;
          case 'error':
            finished = true;
            throw DumboException('${(data as Map)['message'] ?? 'Dumbo could not answer.'}');
        }
      }
      throw const DumboException('The connection to your computer dropped before Dumbo finished.');
    } on DumboException {
      rethrow;
    } catch (e) {
      throw _friendly(e);
    } finally {
      if (!finished) req.abort(); // the person pressed Stop (or left): tell the computer to stop generating
    }
  }

  @override
  Future<List<ChatTurn>> history() async {
    final j = await _json('GET', '/api/history?limit=100');
    final m = j['messages'];
    return m is List
        ? [for (final t in m) if (t is Map && t['content'] is String) ChatTurn('${t['role']}', t['content'] as String)]
        : const [];
  }

  @override
  Future<Brief> brief() async => Brief.fromJson(await _json('GET', '/api/brief'));

  @override
  Future<Reminder> createReminder(String text) async => Reminder.fromJson(await _json('POST', '/api/reminders', body: {'text': text}));

  @override
  Future<Reminder> doneReminder(String id) async => Reminder.fromJson(await _json('POST', '/api/reminders/$id/done'));

  @override
  Future<Reminder> snoozeReminder(String id, int minutes) async =>
      Reminder.fromJson(await _json('POST', '/api/reminders/$id/snooze', body: {'minutes': minutes}));

  @override
  Future<void> deleteReminder(String id) async {
    await _json('DELETE', '/api/reminders/$id');
  }

  @override
  void close() => _http.close(force: true);
}
