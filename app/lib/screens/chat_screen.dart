import 'dart:async';

import 'package:flutter/material.dart';

import '../models/message.dart';
import '../services/constants.dart' as c;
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
  final _controller = TextEditingController();
  final _scroll = ScrollController();
  String _channel = 'vlan';
  String _status = 'starting';
  List<ChatMessage> _messages = const [];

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
    _refreshMessages();
    _sub = _network.events.listen((event) {
      if (!mounted) return;
      if (event.type == 'status') {
        setState(() => _status = event.detail);
      } else if (event.type == 'message') {
        _refreshMessages();
      }
    });
    _network.start();
  }

  void _refreshMessages() {
    final msgs = widget.store.messages(_channel);
    setState(() => _messages = msgs);
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (_scroll.hasClients) {
        _scroll.jumpTo(_scroll.position.maxScrollExtent);
      }
    });
  }

  @override
  void dispose() {
    _sub?.cancel();
    _network.stop();
    _controller.dispose();
    _scroll.dispose();
    super.dispose();
  }

  Future<void> _send() async {
    final text = _controller.text.trim();
    if (text.isEmpty) return;
    _controller.clear();
    try {
      await _network.sendGroupMessage(text, _channel);
    } catch (e) {
      if (!mounted) return;
      ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text('$e')));
    }
  }

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      backgroundColor: const Color(0xFF0F1115),
      appBar: AppBar(
        backgroundColor: const Color(0xFF141820),
        elevation: 0,
        titleSpacing: 16,
        title: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            const Text('EduChat', style: TextStyle(fontSize: 16, fontWeight: FontWeight.w600)),
            Text(_status, style: TextStyle(fontSize: 11, color: Colors.white.withValues(alpha: 0.6))),
          ],
        ),
        actions: [
          Padding(
            padding: const EdgeInsets.only(right: 8),
            child: DropdownButtonHideUnderline(
              child: DropdownButton<String>(
                value: _channel,
                dropdownColor: const Color(0xFF1A1F2A),
                style: const TextStyle(color: Colors.white),
                items: c.channels
                    .map((ch) => DropdownMenuItem(value: ch, child: Text(ch)))
                    .toList(),
                onChanged: (value) {
                  if (value == null) return;
                  setState(() => _channel = value);
                  _refreshMessages();
                },
              ),
            ),
          ),
        ],
      ),
      body: Column(
        children: [
          Expanded(
            child: _messages.isEmpty
                ? Center(
                    child: Text(
                      'No messages in $_channel yet.',
                      style: TextStyle(color: Colors.white.withValues(alpha: 0.35)),
                    ),
                  )
                : ListView.builder(
                    controller: _scroll,
                    padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 12),
                    itemCount: _messages.length,
                    itemBuilder: (context, index) {
                      final m = _messages[index];
                      final mine = m.isOutgoing;
                      return Align(
                        alignment: mine ? Alignment.centerRight : Alignment.centerLeft,
                        child: Container(
                          margin: const EdgeInsets.symmetric(vertical: 4),
                          padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 8),
                          constraints: const BoxConstraints(maxWidth: 520),
                          decoration: BoxDecoration(
                            color: mine ? const Color(0xFF1F6F5C) : const Color(0xFF1A1F2A),
                            borderRadius: BorderRadius.circular(10),
                          ),
                          child: Column(
                            crossAxisAlignment: CrossAxisAlignment.start,
                            children: [
                              if (!mine)
                                Text(
                                  m.senderName,
                                  style: const TextStyle(
                                    fontSize: 11,
                                    fontWeight: FontWeight.w600,
                                    color: Color(0xFF7DD3C7),
                                  ),
                                ),
                              if (!mine) const SizedBox(height: 2),
                              Text(m.content, style: const TextStyle(color: Colors.white, fontSize: 14)),
                              const SizedBox(height: 2),
                              Text(
                                _time(m.timestampMs),
                                style: TextStyle(fontSize: 10, color: Colors.white.withValues(alpha: 0.45)),
                              ),
                            ],
                          ),
                        ),
                      );
                    },
                  ),
          ),
          Container(
            padding: const EdgeInsets.fromLTRB(12, 8, 12, 12),
            color: const Color(0xFF141820),
            child: SafeArea(
              top: false,
              child: Row(
                children: [
                  Expanded(
                    child: TextField(
                      controller: _controller,
                      style: const TextStyle(color: Colors.white),
                      decoration: InputDecoration(
                        hintText: 'Message $_channel...',
                        hintStyle: TextStyle(color: Colors.white.withValues(alpha: 0.3)),
                        filled: true,
                        fillColor: const Color(0xFF1A1F2A),
                        border: OutlineInputBorder(
                          borderRadius: BorderRadius.circular(10),
                          borderSide: BorderSide.none,
                        ),
                        contentPadding: const EdgeInsets.symmetric(horizontal: 12, vertical: 10),
                      ),
                      onSubmitted: (_) => _send(),
                    ),
                  ),
                  const SizedBox(width: 8),
                  IconButton.filled(
                    onPressed: _send,
                    style: IconButton.styleFrom(backgroundColor: const Color(0xFF1F6F5C)),
                    icon: const Icon(Icons.arrow_upward, color: Colors.white),
                  ),
                ],
              ),
            ),
          ),
        ],
      ),
    );
  }

  String _time(int ms) {
    final dt = DateTime.fromMillisecondsSinceEpoch(ms);
    final h = dt.hour.toString().padLeft(2, '0');
    final m = dt.minute.toString().padLeft(2, '0');
    return '$h:$m';
  }
}
