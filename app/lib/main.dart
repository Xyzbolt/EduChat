import 'package:flutter/material.dart';

import 'screens/chat_screen.dart';
import 'services/identity_service.dart';
import 'services/store_service.dart';

void main() {
  WidgetsFlutterBinding.ensureInitialized();
  runApp(const EduChatApp());
}

class T {
  // Inspired by ~/.config/aether/theme/colors.toml
  static const bg = Color(0xFF0C050A);
  static const bg2 = Color(0xFF141016);
  static const panel = Color(0xFF1A141A);
  static const border = Color(0xFF3A2E35);
  static const fg = Color(0xFFFAF5E8);
  static const dim = Color(0xFF8A8488);
  static const accent = Color(0xFFB16462);
  static const green = Color(0xFFE4B869);
  static const cyan = Color(0xFFF3D660);
  static const blue = Color(0xFFB16462);
  static const red = Color(0xFFBE835D);
  static const magenta = Color(0xFFE98D71);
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
        scaffoldBackgroundColor: T.bg,
        colorScheme: const ColorScheme.dark(
          primary: T.accent,
          surface: T.bg2,
          onSurface: T.fg,
        ),
        useMaterial3: true,
        fontFamily: 'monospace',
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
      final tracker = _store.trackerConfig();
      _trackerAddrController.text = tracker.address ?? '';
      _trackerKeyController.text = tracker.key;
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
      setState(() => _error = 'display name and tracker public key are required');
      return;
    }
    setState(() { _loading = true; _error = null; });
    try {
      final identity = await _identityService.create(name);
      if (!mounted) return;
      await _store.setTrackerConfig(addr.isEmpty ? null : addr, key);
      if (!mounted) return;
      _openChat(identity, trackerKey: key, trackerAddress: addr.isEmpty ? null : addr);
    } catch (e) {
      setState(() { _loading = false; _error = '$e'; });
    }
  }

  void _openChat(Identity identity, {String? trackerKey, String? trackerAddress}) {
    final key = trackerKey ?? _trackerKeyController.text.trim();
    if (key.isEmpty) {
      setState(() => _loading = false);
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
        backgroundColor: T.panel,
        title: const Text('connect to tracker', style: TextStyle(color: T.fg, fontFamily: 'monospace')),
        content: Column(
          mainAxisSize: MainAxisSize.min,
          children: [
            Text('signed in as ${identity.displayName}', style: const TextStyle(fontSize: 12, color: T.dim, fontFamily: 'monospace')),
            const SizedBox(height: 12),
            _termField(_trackerKeyController, 'tracker public key (base64)'),
            const SizedBox(height: 8),
            _termField(_trackerAddrController, 'tracker address ip:port (optional)'),
          ],
        ),
        actions: [
          TextButton(
            onPressed: () async {
              final key = _trackerKeyController.text.trim();
              final address = _trackerAddrController.text.trim();
              if (key.isEmpty) return;
              await _store.setTrackerConfig(address.isEmpty ? null : address, key);
              if (!context.mounted) return;
              Navigator.of(context).pop();
              _openChat(
                identity,
                trackerKey: key,
                trackerAddress: address.isEmpty ? null : address,
              );
            },
            child: const Text('connect', style: TextStyle(color: T.green, fontFamily: 'monospace')),
          ),
        ],
      ),
    );
  }

  static Widget _termField(TextEditingController c, String label) {
    return TextField(
      controller: c,
      style: const TextStyle(color: T.fg, fontFamily: 'monospace', fontSize: 13),
      cursorColor: T.green,
      decoration: InputDecoration(
        labelText: label,
        labelStyle: const TextStyle(color: T.dim, fontFamily: 'monospace'),
        enabledBorder: const OutlineInputBorder(borderSide: BorderSide(color: T.border)),
        focusedBorder: const OutlineInputBorder(borderSide: BorderSide(color: T.accent)),
        filled: true,
        fillColor: T.bg,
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
      return const Scaffold(backgroundColor: T.bg, body: Center(child: CircularProgressIndicator(color: T.accent)));
    }
    return Scaffold(
      backgroundColor: T.bg,
      body: Center(
        child: ConstrainedBox(
          constraints: const BoxConstraints(maxWidth: 520),
          child: Padding(
            padding: const EdgeInsets.all(24),
            child: Container(
              padding: const EdgeInsets.all(20),
              decoration: BoxDecoration(
                color: T.bg2,
                border: Border.all(color: T.border),
                borderRadius: BorderRadius.circular(4),
              ),
              child: Column(
                mainAxisSize: MainAxisSize.min,
                crossAxisAlignment: CrossAxisAlignment.stretch,
                children: [
                  const Text('educhat', style: TextStyle(fontSize: 28, fontWeight: FontWeight.w700, color: T.fg, fontFamily: 'monospace')),
                  const SizedBox(height: 4),
                  const Text('> minimal LAN chat', style: TextStyle(color: T.dim, fontFamily: 'monospace', fontSize: 13)),
                  const SizedBox(height: 20),
                  _termField(_nameController, 'display name'),
                  const SizedBox(height: 10),
                  _termField(_trackerKeyController, 'tracker public key (base64)'),
                  const SizedBox(height: 10),
                  _termField(_trackerAddrController, 'tracker address ip:port (optional)'),
                  if (_error != null) ...[
                    const SizedBox(height: 10),
                    Text('! $_error', style: const TextStyle(color: T.red, fontFamily: 'monospace', fontSize: 12)),
                  ],
                  const SizedBox(height: 16),
                  Align(
                    alignment: Alignment.centerLeft,
                    child: TextButton(
                      onPressed: _create,
                      style: TextButton.styleFrom(
                        backgroundColor: T.panel,
                        side: const BorderSide(color: T.accent),
                        padding: const EdgeInsets.symmetric(horizontal: 16, vertical: 12),
                        shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(2)),
                      ),
                      child: const Text('[ create identity ]', style: TextStyle(color: T.green, fontFamily: 'monospace')),
                    ),
                  ),
                ],
              ),
            ),
          ),
        ),
      ),
    );
  }
}
