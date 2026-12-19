import 'package:flutter/material.dart';

import 'screens/chat_screen.dart';
import 'services/identity_service.dart';
import 'services/store_service.dart';

void main() {
  WidgetsFlutterBinding.ensureInitialized();
  runApp(const EduChatApp());
}

class EduChatApp extends StatelessWidget {
  const EduChatApp({super.key});

  @override
  Widget build(BuildContext context) {
    return MaterialApp(
      title: 'EduChat',
      debugShowCheckedModeBanner: false,
      theme: ThemeData(
        brightness: Brightness.dark,
        colorScheme: ColorScheme.fromSeed(
          seedColor: const Color(0xFF1F6F5C),
          brightness: Brightness.dark,
        ),
        useMaterial3: true,
      ),
      home: const BootstrapScreen(),
    );
  }
}

class BootstrapScreen extends StatefulWidget {
  const BootstrapScreen({super.key});

  @override
  State<BootstrapScreen> createState() => _BootstrapScreenState();
}

class _BootstrapScreenState extends State<BootstrapScreen> {
  final _identityService = IdentityService();
  final _store = StoreService();
  final _nameController = TextEditingController();
  final _trackerKeyController = TextEditingController();
  final _trackerAddrController = TextEditingController();
  bool _loading = true;
  String? _error;

  @override
  void initState() {
    super.initState();
    _init();
  }

  Future<void> _init() async {
    await _store.load();
    final identity = await _identityService.load();
    if (!mounted) return;
    if (identity != null) {
      _openChat(identity);
      return;
    }
    setState(() => _loading = false);
  }

  Future<void> _create() async {
    final name = _nameController.text.trim();
    final key = _trackerKeyController.text.trim();
    final addr = _trackerAddrController.text.trim();
    if (name.isEmpty || key.isEmpty) {
      setState(() => _error = 'Display name and tracker public key are required.');
      return;
    }
    setState(() {
      _loading = true;
      _error = null;
    });
    try {
      final identity = await _identityService.create(name);
      if (!mounted) return;
      _openChat(identity, trackerKey: key, trackerAddress: addr.isEmpty ? null : addr);
    } catch (e) {
      setState(() {
        _loading = false;
        _error = '$e';
      });
    }
  }

  void _openChat(Identity identity, {String? trackerKey, String? trackerAddress}) {
    // For returning users, require key entry if not passed (kept simple).
    final key = trackerKey ?? _trackerKeyController.text.trim();
    if (key.isEmpty) {
      setState(() {
        _loading = false;
      });
      // Show key prompt for existing identity.
      _showKeyPrompt(identity);
      return;
    }
    Navigator.of(context).pushReplacement(MaterialPageRoute(
      builder: (_) => ChatScreen(
        identity: identity,
        identityService: _identityService,
        store: _store,
        trackerAddress: trackerAddress ?? (_trackerAddrController.text.trim().isEmpty ? null : _trackerAddrController.text.trim()),
        trackerPublicId: key,
      ),
    ));
  }

  void _showKeyPrompt(Identity identity) {
    showDialog<void>(
      context: context,
      barrierDismissible: false,
      builder: (context) => AlertDialog(
        backgroundColor: const Color(0xFF141820),
        title: const Text('Connect to tracker'),
        content: Column(
          mainAxisSize: MainAxisSize.min,
          children: [
            Text('Signed in as ${identity.displayName}', style: const TextStyle(fontSize: 12)),
            const SizedBox(height: 12),
            TextField(
              controller: _trackerKeyController,
              decoration: const InputDecoration(labelText: 'Tracker public key (base64)'),
            ),
            const SizedBox(height: 8),
            TextField(
              controller: _trackerAddrController,
              decoration: const InputDecoration(labelText: 'Tracker address (ip:port, optional)'),
            ),
          ],
        ),
        actions: [
          FilledButton(
            onPressed: () {
              final key = _trackerKeyController.text.trim();
              if (key.isEmpty) return;
              Navigator.of(context).pop();
              _openChat(identity, trackerKey: key, trackerAddress: _trackerAddrController.text.trim().isEmpty ? null : _trackerAddrController.text.trim());
            },
            child: const Text('Continue'),
          ),
        ],
      ),
    );
  }

  @override
  void dispose() {
    _nameController.dispose();
    _trackerKeyController.dispose();
    _trackerAddrController.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    if (_loading) {
      return const Scaffold(
        backgroundColor: Color(0xFF0F1115),
        body: Center(child: CircularProgressIndicator()),
      );
    }
    return Scaffold(
      backgroundColor: const Color(0xFF0F1115),
      body: Center(
        child: ConstrainedBox(
          constraints: const BoxConstraints(maxWidth: 420),
          child: Padding(
            padding: const EdgeInsets.all(24),
            child: Column(
              mainAxisSize: MainAxisSize.min,
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: [
                const Text('EduChat', style: TextStyle(fontSize: 28, fontWeight: FontWeight.w700)),
                const SizedBox(height: 6),
                Text('Minimal LAN chat', style: TextStyle(color: Colors.white.withValues(alpha: 0.6))),
                const SizedBox(height: 24),
                TextField(
                  controller: _nameController,
                  decoration: const InputDecoration(labelText: 'Display name', border: OutlineInputBorder()),
                ),
                const SizedBox(height: 12),
                TextField(
                  controller: _trackerKeyController,
                  decoration: const InputDecoration(labelText: 'Tracker public key (base64)', border: OutlineInputBorder()),
                ),
                const SizedBox(height: 12),
                TextField(
                  controller: _trackerAddrController,
                  decoration: const InputDecoration(labelText: 'Tracker address ip:port (optional)', border: OutlineInputBorder()),
                ),
                if (_error != null) ...[
                  const SizedBox(height: 10),
                  Text(_error!, style: const TextStyle(color: Colors.redAccent)),
                ],
                const SizedBox(height: 16),
                FilledButton(
                  onPressed: _create,
                  style: FilledButton.styleFrom(backgroundColor: const Color(0xFF1F6F5C), padding: const EdgeInsets.symmetric(vertical: 14)),
                  child: const Text('Create identity & join'),
                ),
              ],
            ),
          ),
        ),
      ),
    );
  }
}
