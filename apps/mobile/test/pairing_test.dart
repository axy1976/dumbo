import 'dart:convert';

import 'package:dumbo_mobile/pairing.dart';
import 'package:flutter_test/flutter_test.dart';

void main() {
  group('pinOf (vectors computed by dumbo/phone.py pin_of)', () {
    test('matches the Python implementation bit for bit', () {
      expect(pinOf('2efdbf6eb2f3ac71c5c7d83bfa9daa047d18d7c41e822642b85ec62d823ba389'), '5VYVYVNJ');
      expect(pinOf('ae448ac86c4e8e4dec645729708ef41873ae79c6dff84eff73360989487f08e5'), 'NS28NJ3C');
      expect(pinOf('ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad'), 'Q9W1DFWF');
    });
    test('edges: all zeros, all ones, the 00001 x8 pattern, only the first 5 bytes count', () {
      expect(pinOf('00' * 32), '00000000');
      expect(pinOf('ff' * 32), 'ZZZZZZZZ');
      expect(pinOf('0842108421${'00' * 27}'), '11111111');
      expect(pinOf('0842108421${'ff' * 27}'), '11111111');
    });
  });

  test('fingerprintHex is SHA-256 in lowercase hex', () {
    expect(fingerprintHex(utf8.encode('abc')), 'ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad');
  });

  group('PairingCode.tryParse', () {
    test('splits the secret half from the certificate half', () {
      final c = PairingCode.tryParse('ABCD-2345-5VYV-YVNJ')!;
      expect(c.secret, 'ABCD2345');
      expect(c.pin, '5VYVYVNJ');
    });
    test('forgives case, spaces, dashes and look-alike letters', () {
      final c = PairingCode.tryParse(' abcd 2345\n5vyv-yvnj ')!;
      expect((c.secret, c.pin), ('ABCD2345', '5VYVYVNJ'));
      final d = PairingCode.tryParse('OoIl-0011-ABCD-EFGH')!;
      expect(d.secret, '00110011');
    });
    test('refuses anything that is not 16 characters of the alphabet', () {
      for (final bad in ['', 'ABCD-2345', 'ABCD-2345-5VYV-YVNJ-X', 'ABCD-2345-5VYV-YVNU', 'ABCD-2345-5VYV-YVN!'.replaceAll('!', ''), '????-????-????-????']) {
        expect(PairingCode.tryParse(bad), isNull, reason: bad);
      }
    });
  });

  group('parseAddress', () {
    test('host and port', () {
      expect(parseAddress('192.168.1.5:8766'), (host: '192.168.1.5', port: 8766));
      expect(parseAddress(' https://192.168.1.5:9000/ '), (host: '192.168.1.5', port: 9000));
      expect(parseAddress('mac.local'), (host: 'mac.local', port: 8766));
    });
    test('refuses what is not an address', () {
      for (final bad in ['', ':8766', 'a:b', 'a:0', 'a:70000', 'a b', 'a/b', 'user@host', '192.168.1.5:8766/api']) {
        expect(parseAddress(bad), isNull, reason: bad);
      }
    });
  });
}
