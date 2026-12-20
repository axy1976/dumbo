import 'dart:async';

import 'package:flutter/material.dart';

import '../dumbo_client.dart';
import '../pairing.dart';

typedef PairFn = Future<PairedDevice> Function({
  required String host,
  required int port,
  required PairingCode code,
  String deviceName,
});

class PairScreen extends StatefulWidget {
  /// Keeps the new pairing. May fail (see [VaultException]); the message is shown and nothing moves on.
  final FutureOr<void> Function(PairedDevice device) onPaired;
  final PairFn pair;
  final String? notice;

  const PairScreen({super.key, required this.onPaired, this.pair = pairWithComputer, this.notice});

  @override
  State<PairScreen> createState() => _PairScreenState();
}

class _PairScreenState extends State<PairScreen> {
  final _address = TextEditingController();
  final _code = TextEditingController();
  final _name = TextEditingController(text: 'My phone');
  bool _busy = false;
  String? _error;

  @override
  void dispose() {
    _address.dispose();
    _code.dispose();
    _name.dispose();
    super.dispose();
  }

  Future<void> _submit() async {
    final addr = parseAddress(_address.text);
    final code = PairingCode.tryParse(_code.text);
    if (addr == null) {
      setState(() => _error = "That address doesn't look right. It's shown on your computer, like 192.168.1.5:8766.");
      return;
    }
    if (code == null) {
      setState(() => _error = 'The code is 16 letters and numbers, like ABCD-2345-9F3K-Q7XA.');
      return;
    }
    setState(() {
      _busy = true;
      _error = null;
    });
    try {
      final device = await widget.pair(
        host: addr.host,
        port: addr.port,
        code: code,
        deviceName: _name.text.trim().isEmpty ? 'My phone' : _name.text.trim(),
      );
      if (!mounted) return;
      await widget.onPaired(device);
    } on DumboException catch (e) {
      if (mounted) setState(() => _error = e.message);
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    final scheme = Theme.of(context).colorScheme;
    return Scaffold(
      appBar: AppBar(title: const Text('Connect to your computer')),
      body: SafeArea(
        child: ListView(
          padding: const EdgeInsets.all(20),
          children: [
            if (widget.notice != null)
              Padding(
                padding: const EdgeInsets.only(bottom: 16),
                child: Text(widget.notice!, key: const Key('notice'), style: TextStyle(color: scheme.tertiary)),
              ),
            const Text(
              'On your computer, open Dumbo → Phone, turn on phone access, and press “Make a pairing code”. '
              'Then type what it shows here. Do this on a network you trust (your home Wi-Fi).',
            ),
            const SizedBox(height: 20),
            TextField(
              key: const Key('address'),
              controller: _address,
              enabled: !_busy,
              keyboardType: TextInputType.url,
              autocorrect: false,
              decoration: const InputDecoration(labelText: 'Computer address', hintText: '192.168.1.5:8766', border: OutlineInputBorder()),
            ),
            const SizedBox(height: 14),
            TextField(
              key: const Key('code'),
              controller: _code,
              enabled: !_busy,
              autocorrect: false,
              textCapitalization: TextCapitalization.characters,
              decoration: const InputDecoration(labelText: 'Pairing code', hintText: 'ABCD-2345-9F3K-Q7XA', border: OutlineInputBorder()),
            ),
            const SizedBox(height: 14),
            TextField(
              key: const Key('name'),
              controller: _name,
              enabled: !_busy,
              maxLength: 40,
              decoration: const InputDecoration(labelText: 'Name for this phone', border: OutlineInputBorder()),
            ),
            if (_error != null)
              Padding(
                padding: const EdgeInsets.only(bottom: 12),
                child: Text(_error!, key: const Key('pair-error'), style: TextStyle(color: scheme.error)),
              ),
            FilledButton(
              key: const Key('pair'),
              onPressed: _busy ? null : _submit,
              child: _busy
                  ? const SizedBox(width: 20, height: 20, child: CircularProgressIndicator(strokeWidth: 2))
                  : const Text('Pair'),
            ),
            const SizedBox(height: 12),
            Text(
              'The first half of the code proves it’s you; the second half checks this really is your computer. '
              'Codes work once and expire after three minutes.',
              style: TextStyle(fontSize: 12, color: scheme.onSurface.withValues(alpha: 0.6)),
            ),
          ],
        ),
      ),
    );
  }
}
