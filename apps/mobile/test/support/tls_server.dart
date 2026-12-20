import 'dart:convert';
import 'dart:io';

import 'package:crypto/crypto.dart';

/// A throwaway self-signed certificate, made with the system's openssl (like the phone will meet).
class TestCert {
  final String certPath;
  final String keyPath;
  final String fingerprint;
  TestCert(this.certPath, this.keyPath, this.fingerprint);

  static Future<TestCert> create(Directory dir, String name) async {
    final cert = '${dir.path}/$name-cert.pem', key = '${dir.path}/$name-key.pem';
    final r = await Process.run('openssl', [
      'req', '-x509', '-newkey', 'ec', '-pkeyopt', 'ec_paramgen_curve:prime256v1', '-nodes',
      '-keyout', key, '-out', cert, '-days', '2', '-subj', '/CN=dumbo-test',
    ]);
    if (r.exitCode != 0) throw StateError('openssl failed: ${r.stderr}');
    final pem = File(cert).readAsStringSync();
    final b64 = pem.replaceAll(RegExp(r'-----[A-Z ]+-----|\s'), '');
    return TestCert(cert, key, sha256.convert(base64.decode(b64)).toString());
  }
}

class Seen {
  final String method;
  final String path;
  final String? authorization;
  final String body;
  Seen(this.method, this.path, this.authorization, this.body);
}

typedef Handler = Future<void> Function(HttpRequest request, Seen seen);

/// A TLS server on 127.0.0.1 that records what it was sent.
class TestServer {
  final HttpServer server;
  final List<Seen> seen = [];
  final List<HttpRequest> open = [];
  TestServer._(this.server);

  int get port => server.port;

  static Future<TestServer> start(TestCert cert, Handler handler) async {
    final ctx = SecurityContext()
      ..useCertificateChain(cert.certPath)
      ..usePrivateKey(cert.keyPath);
    final s = TestServer._(await HttpServer.bindSecure('127.0.0.1', 0, ctx));
    s.server.listen((req) async {
      final body = await utf8.decoder.bind(req).join();
      final seen = Seen(req.method, req.uri.path + (req.uri.hasQuery ? '?${req.uri.query}' : ''),
          req.headers.value(HttpHeaders.authorizationHeader), body);
      s.seen.add(seen);
      s.open.add(req);
      try {
        await handler(req, seen);
      } catch (_) {
        // the client went away
      }
    });
    return s;
  }

  Future<void> stop() => server.close(force: true);
}

Future<void> json(HttpRequest req, int status, Object body) async {
  req.response
    ..statusCode = status
    ..headers.contentType = ContentType.json
    ..write(jsonEncode(body));
  await req.response.close();
}
