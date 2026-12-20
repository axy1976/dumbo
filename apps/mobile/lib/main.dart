import 'package:flutter/material.dart';

import 'dumbo_client.dart';
import 'screens/chat_screen.dart';
import 'screens/pair_screen.dart';

void main() {
  runApp(const DumboApp(vault: SecureVault()));
}

class DumboApp extends StatelessWidget {
  final DeviceVault vault;
  final DumboApi Function(PairedDevice device)? apiFor;
  final PairFn pair;

  const DumboApp({super.key, required this.vault, this.apiFor, this.pair = pairWithComputer});

  @override
  Widget build(BuildContext context) {
    return MaterialApp(
      title: 'Dumbo',
      theme: ThemeData(
        useMaterial3: true,
        colorScheme: ColorScheme.fromSeed(seedColor: const Color(0xFF38BDF8), brightness: Brightness.dark),
      ),
      home: Gate(vault: vault, apiFor: apiFor ?? (d) => DumboClient(d), pair: pair),
    );
  }
}

/// Shows the pairing screen until this phone is paired, then the chat. If the computer stops
/// accepting the phone (it was removed there), goes back to pairing with a plain explanation.
class Gate extends StatefulWidget {
  final DeviceVault vault;
  final DumboApi Function(PairedDevice device) apiFor;
  final PairFn pair;
  const Gate({super.key, required this.vault, required this.apiFor, required this.pair});

  @override
  State<Gate> createState() => _GateState();
}

class _GateState extends State<Gate> {
  bool _loading = true;
  PairedDevice? _device;
  String? _notice;
  VaultException? _vaultError;

  @override
  void initState() {
    super.initState();
    _open();
  }

  /// Reads the stored pairing. If the phone's secure storage won't open, say so — never a spinner that
  /// never ends.
  Future<void> _open() async {
    setState(() {
      _loading = true;
      _vaultError = null;
    });
    try {
      final d = await widget.vault.load();
      if (!mounted) return;
      setState(() {
        _device = d;
        _loading = false;
      });
    } on VaultException catch (e) {
      if (!mounted) return;
      setState(() {
        _vaultError = e;
        _loading = false;
      });
    }
  }

  Future<void> _unpair({String? notice}) async {
    try {
      await widget.vault.clear();
    } on VaultException catch (e) {
      // Forgetting must not look like it worked when it didn't.
      if (mounted) setState(() => _vaultError = e);
      return;
    }
    if (mounted) {
      setState(() {
        _device = null;
        _notice = notice;
      });
    }
  }

  @override
  Widget build(BuildContext context) {
    if (_loading) return const Scaffold(body: Center(child: CircularProgressIndicator()));
    final problem = _vaultError;
    if (problem != null) return _VaultProblem(error: problem, onRetry: _open);
    final device = _device;
    if (device == null) {
      return PairScreen(
        notice: _notice,
        pair: widget.pair,
        onPaired: (d) async {
          await widget.vault.save(d);
          if (mounted) setState(() => _device = d);
        },
      );
    }
    return ChatScreen(
      key: ValueKey(device.token),
      api: widget.apiFor(device),
      computerName: device.name,
      onForget: () => _unpair(),
      onRevoked: () => _unpair(notice: const RevokedException().message),
    );
  }
}

class _VaultProblem extends StatelessWidget {
  final VaultException error;
  final VoidCallback onRetry;
  const _VaultProblem({required this.error, required this.onRetry});

  @override
  Widget build(BuildContext context) {
    final scheme = Theme.of(context).colorScheme;
    return Scaffold(
      appBar: AppBar(title: const Text('Dumbo')),
      body: Padding(
        padding: const EdgeInsets.all(24),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Text(error.message, key: const Key('vault-error'), style: const TextStyle(fontSize: 16)),
            if (error.detail.isNotEmpty) ...[
              const SizedBox(height: 8),
              Text(error.detail, key: const Key('vault-detail'), style: TextStyle(fontSize: 12, color: scheme.onSurface.withValues(alpha: 0.6))),
            ],
            const SizedBox(height: 16),
            const Text('Nothing was sent anywhere.'),
            const SizedBox(height: 16),
            FilledButton(key: const Key('vault-retry'), onPressed: onRetry, child: const Text('Try again')),
          ],
        ),
      ),
    );
  }
}
