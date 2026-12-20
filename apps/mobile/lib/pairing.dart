import 'package:crypto/crypto.dart';

/// Crockford base32: no I, L, O, U, so nothing is mistaken for 1 or 0 when read off a screen.
const String _alphabet = '0123456789ABCDEFGHJKMNPQRSTVWXYZ';

/// SHA-256 of a DER certificate, as lowercase hex. This is what the phone pins.
String fingerprintHex(List<int> der) => sha256.convert(der).toString();

/// The first 40 bits of a fingerprint as 8 characters — the second half of the pairing code.
/// (Must agree, bit for bit, with `pin_of` in dumbo/phone.py; the tests share its vectors.)
String pinOf(String fingerprintHex) {
  var n = 0;
  for (var i = 0; i < 10; i += 2) {
    n = (n << 8) | int.parse(fingerprintHex.substring(i, i + 2), radix: 16);
  }
  final out = StringBuffer();
  for (var i = 0; i < 8; i++) {
    out.write(_alphabet[(n >> (35 - 5 * i)) & 31]);
  }
  return out.toString();
}

/// What the person typed from the computer's screen: `ABCD-2345-9F3K-Q7XA`.
///
/// The first 8 characters are the secret half (sent to the computer, once). The last 8 are the
/// first 40 bits of the computer's certificate fingerprint: the phone checks them against the
/// certificate it is *shown* before it sends anything, so a different machine on the same Wi-Fi
/// never learns the secret.
class PairingCode {
  final String secret;
  final String pin;
  const PairingCode(this.secret, this.pin);

  /// Case, spaces and dashes don't matter; O reads as 0 and I/L as 1. Anything else → null.
  static PairingCode? tryParse(String text) {
    final t = text
        .replaceAll(RegExp(r'[^0-9A-Za-z]'), '')
        .toUpperCase()
        .replaceAll('O', '0')
        .replaceAll('I', '1')
        .replaceAll('L', '1');
    if (t.length != 16) return null;
    for (final c in t.split('')) {
      if (!_alphabet.contains(c)) return null;
    }
    return PairingCode(t.substring(0, 8), t.substring(8));
  }
}

/// `192.168.1.5:8766` → (host, port). Also accepts `https://…` and a trailing slash.
({String host, int port})? parseAddress(String text, {int defaultPort = 8766}) {
  var t = text.trim();
  t = t.replaceFirst(RegExp(r'^https?://'), '').replaceFirst(RegExp(r'/+$'), '');
  if (t.isEmpty || t.contains('/') || t.contains(' ') || t.contains('@')) return null;
  final i = t.lastIndexOf(':');
  if (i == -1) return (host: t, port: defaultPort);
  final port = int.tryParse(t.substring(i + 1));
  final host = t.substring(0, i);
  if (host.isEmpty || port == null || port < 1 || port > 65535) return null;
  return (host: host, port: port);
}
