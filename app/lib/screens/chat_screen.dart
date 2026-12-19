import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';

import '../main.dart' show T;
import '../models/message.dart';
import '../services/identity_service.dart';
import '../services/network_service.dart';
import '../services/store_service.dart';

class ChatScreen extends StatefulWidget {
  final Identity identity;
  final IdentityService identityService;
  final StoreService store;
  final String? trackerAddress;
  final String trackerPublicId;

  const ChatScreen({
    super.key,
    required this.identity,
    required this.identityService,
    required this.store,
    required this.trackerAddress,
    required this.trackerPublicId,
  });

  @override
  State<ChatScreen> createState() => _ChatScreenState();
}

class _ChatScreenState extends State<ChatScreen> {
  late final NetworkService _network;
  StreamSubscription<NetworkEvent>? _sub;
  final _input = TextEditingController();
  final _scroll = ScrollController();
  final _focus = FocusNode();

  String _channel = 'vlan';
  String? _dmPeer; // when set, we're in DM mode
  String _status = 'starting';
  List<ChatMessage> _messages = const [];
  final List<String> _log = [];

  String get _conversationId => _dmPeer == null ? _channel : 'dm:$_dmPeer';

  @override
  void initState() {
    super.initState();
    _network = NetworkService(
      identity: widget.identity,
      identityService: widget.identityService,
      store: widget.store,
      trackerAddress: widget.trackerAddress,
      trackerPublicId: widget.trackerPublicId,
    );
    _log.add('educhat terminal');
    _log.add('type /help for commands');
    _log.add('id: ${widget.identity.publicId}');
    _refreshMessages();
    _sub = _network.events.listen((event) {
      if (!mounted) return;
      if (event.type == 'status') {
        setState(() {
          _status = event.detail;
          _log.add('* ${event.detail}');
        });
      } else if (event.type == 'message') {
        _refreshMessages();
      } else if (event.type == 'file_received') {
        final path = event.data?['path'];
        setState(() => _log.add('* file received: $path'));
        _refreshMessages();
      } else if (event.type == 'file_offer') {
        final name = event.data?['name'];
        final from = event.data?['from'];
        setState(() => _log.add('* file offer from ${_short(from?.toString() ?? '')}: $name (auto-accepting)'));
        _refreshMessages();
      }
    });
    _network.start();
  }

  @override
  void dispose() {
    _sub?.cancel();
    _network.stop();
    _input.dispose();
    _scroll.dispose();
    _focus.dispose();
    super.dispose();
  }

  void _refreshMessages() {
    final msgs = widget.store.messages(_conversationId);
    setState(() => _messages = msgs);
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (_scroll.hasClients) {
        _scroll.jumpTo(_scroll.position.maxScrollExtent);
      }
    });
  }

  String _short(String id) => id.length > 12 ? '${id.substring(0, 12)}…' : id;

  void _appendLog(String line) {
    setState(() => _log.add(line));
  }

  Future<void> _handleSubmit(String raw) async {
    final text = raw.trim();
    if (text.isEmpty) return;
    _input.clear();

    if (text.startsWith('/')) {
      await _handleCommand(text);
      return;
    }

    try {
      if (_dmPeer != null) {
        await _network.sendDmMessage(_dmPeer!, text);
      } else {
        await _network.sendGroupMessage(text, _channel);
      }
      _refreshMessages();
    } catch (e) {
      _appendLog('! $e');
    }
    _focus.requestFocus();
  }

  Future<void> _handleCommand(String text) async {
    final parts = text.split(RegExp(r'\s+'));
    final cmd = parts[0].toLowerCase();
    final arg = parts.length > 1 ? parts.sublist(1).join(' ').trim() : '';

    switch (cmd) {
      case '/help':
        _appendLog('commands: /c vlan|university  /dm <public_id>  /dmoff  /file <path>  /id  /status  /peers  /clear  /help');
        break;
      case '/c':
        if (arg == 'vlan' || arg == 'university') {
          setState(() {
            _channel = arg;
            _dmPeer = null;
          });
          _appendLog('* channel: $_channel');
          _refreshMessages();
        } else {
          _appendLog('! usage: /c vlan|university');
        }
        break;
      case '/dm':
        if (arg.isEmpty) {
          _appendLog('! usage: /dm <public_id>');
        } else {
          setState(() => _dmPeer = arg);
          _appendLog('* dm mode: ${_short(arg)} (messages will auto-request if needed)');
          _refreshMessages();
        }
        break;
      case '/dmoff':
        setState(() => _dmPeer = null);
        _appendLog('* back to channel: $_channel');
        _refreshMessages();
        break;
      case '/file':
        if (arg.isEmpty) {
          _appendLog('! usage: /file <path>');
        } else if (_dmPeer == null) {
          _appendLog('! enter dm mode first: /dm <public_id>');
        } else {
          try {
            await _network.sendFileOffer(_dmPeer!, arg);
            _appendLog('* file offer sent: $arg');
            _refreshMessages();
          } catch (e) {
            _appendLog('! $e');
          }
        }
        break;
      case '/id':
        _appendLog('id: ${widget.identity.publicId}');
        await Clipboard.setData(ClipboardData(text: widget.identity.publicId));
        _appendLog('* copied public id to clipboard');
        break;
      case '/status':
        _appendLog('* $_status');
        _appendLog('* addr=${_network.subnet}/${_network.prefix} broadcast=${_network.broadcast} role=${_network.role}');
        break;
      case '/peers':
        final peers = widget.store.conversations().where((c) => c.kind == 'dm').toList();
        if (peers.isEmpty) {
          _appendLog('* no dm conversations');
        } else {
          for (final p in peers) {
            _appendLog('* dm ${_short(p.peerId)} state=${p.state}');
          }
        }
        break;
      case '/clear':
        setState(() => _log.clear());
        break;
      default:
        _appendLog('! unknown command: $cmd (try /help)');
    }
  }

  @override
  Widget build(BuildContext context) {
    final title = _dmPeer == null ? '#$_channel' : 'dm:${_short(_dmPeer!)}';
    return Scaffold(
      backgroundColor: T.bg,
      body: SafeArea(
        child: Column(
          children: [
            // Header
            Container(
              width: double.infinity,
              padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 10),
              decoration: const BoxDecoration(
                color: T.bg2,
                border: Border(bottom: BorderSide(color: T.border)),
              ),
              child: Row(
                children: [
                  const Text('educhat', style: TextStyle(color: T.green, fontWeight: FontWeight.w700, fontFamily: 'monospace')),
                  const SizedBox(width: 12),
                  Text(title, style: const TextStyle(color: T.cyan, fontFamily: 'monospace')),
                  const Spacer(),
                  Text(_status, style: const TextStyle(color: T.dim, fontSize: 11, fontFamily: 'monospace')),
                ],
              ),
            ),

            // Main terminal area
            Expanded(
              child: Container(
                color: T.bg,
                child: ListView(
                  controller: _scroll,
                  padding: const EdgeInsets.all(12),
                  children: [
                    // status/log lines
                    for (final line in _log.take(_log.length > 120 ? 120 : _log.length))
                      Padding(
                        padding: const EdgeInsets.only(bottom: 2),
                        child: Text(
                          line,
                          style: TextStyle(
                            color: line.startsWith('!') ? T.red : (line.startsWith('*') ? T.dim : T.fg),
                            fontFamily: 'monospace',
                            fontSize: 12,
                            height: 1.35,
                          ),
                        ),
                      ),
                    const SizedBox(height: 8),
                    const Divider(color: T.border, height: 1),
                    const SizedBox(height: 8),
                    if (_messages.isEmpty)
                      const Text('no messages yet.', style: TextStyle(color: T.dim, fontFamily: 'monospace', fontSize: 12))
                    else
                      for (final m in _messages) _messageLine(m),
                  ],
                ),
              ),
            ),

            // Prompt / input
            Container(
              padding: const EdgeInsets.fromLTRB(12, 8, 12, 10),
              decoration: const BoxDecoration(
                color: T.bg2,
                border: Border(top: BorderSide(color: T.border)),
              ),
              child: Row(
                children: [
                  Text(
                    _dmPeer == null ? '[$_channel]> ' : '[dm]> ',
                    style: const TextStyle(color: T.green, fontFamily: 'monospace', fontSize: 13),
                  ),
                  Expanded(
                    child: TextField(
                      controller: _input,
                      focusNode: _focus,
                      autofocus: true,
                      style: const TextStyle(color: T.fg, fontFamily: 'monospace', fontSize: 13),
                      cursorColor: T.green,
                      decoration: const InputDecoration(
                        isDense: true,
                        border: InputBorder.none,
                        hintText: 'type a message or /help',
                        hintStyle: TextStyle(color: T.dim, fontFamily: 'monospace', fontSize: 13),
                      ),
                      onSubmitted: _handleSubmit,
                    ),
                  ),
                  const SizedBox(width: 8),
                  TextButton(
                    onPressed: () => _handleSubmit(_input.text),
                    style: TextButton.styleFrom(
                      foregroundColor: T.green,
                      padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 8),
                      minimumSize: Size.zero,
                      tapTargetSize: MaterialTapTargetSize.shrinkWrap,
                    ),
                    child: const Text('[send]', style: TextStyle(fontFamily: 'monospace')),
                  ),
                ],
              ),
            ),
          ],
        ),
      ),
    );
  }

  Widget _messageLine(ChatMessage m) {
    final ts = _fmtTime(m.timestampMs);
    final mine = m.isOutgoing;
    final name = mine ? 'you' : m.senderName;
    final nameColor = mine ? T.green : T.cyan;
    final state = mine && m.state != 'sent' ? ' [${m.state}]' : '';
    return Padding(
      padding: const EdgeInsets.only(bottom: 4),
      child: SelectableText.rich(
        TextSpan(children: [
          TextSpan(text: '$ts ', style: const TextStyle(color: T.dim, fontFamily: 'monospace', fontSize: 12)),
          const TextSpan(text: '<', style: TextStyle(color: T.dim, fontFamily: 'monospace', fontSize: 12)),
          TextSpan(text: name, style: TextStyle(color: nameColor, fontFamily: 'monospace', fontSize: 12, fontWeight: FontWeight.w600)),
          const TextSpan(text: '> ', style: TextStyle(color: T.dim, fontFamily: 'monospace', fontSize: 12)),
          TextSpan(text: m.content, style: const TextStyle(color: T.fg, fontFamily: 'monospace', fontSize: 12, height: 1.35)),
          if (state.isNotEmpty)
            TextSpan(text: state, style: const TextStyle(color: T.dim, fontFamily: 'monospace', fontSize: 11)),
        ]),
      ),
    );
  }

  String _fmtTime(int ms) {
    final dt = DateTime.fromMillisecondsSinceEpoch(ms);
    final h = dt.hour.toString().padLeft(2, '0');
    final m = dt.minute.toString().padLeft(2, '0');
    return '$h:$m';
  }
}
