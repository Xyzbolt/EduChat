import 'dart:async';
import 'dart:convert';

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
  final _dmTarget = TextEditingController();
  final _trackerAddrEdit = TextEditingController();
  final _trackerKeyEdit = TextEditingController();

  int _tab = 0; // 0=vlan, 1=university, 2=dms
  String? _dmPeer;
  String _status = 'starting';
  List<ChatMessage> _messages = const [];
  final List<String> _log = [];

  String get _channel => _tab == 1 ? 'university' : 'vlan';
  String get _conversationId =>
      (_tab == 2 && _dmPeer != null) ? 'dm:$_dmPeer' : _channel;
  String get _title {
    if (_tab == 0) return '#vlan';
    if (_tab == 1) return '#university';
    if (_dmPeer == null) return 'direct messages';
    final peer = widget.store.peer(_dmPeer!);
    final name = peer?.displayName;
    if (name != null && name.isNotEmpty) return 'dm: $name';
    return 'dm: ${_short(_dmPeer!)}';
  }

  @override
  void initState() {
    super.initState();
    final savedTracker = widget.store.trackerConfig();
    _trackerAddrEdit.text = widget.trackerAddress ?? savedTracker.address ?? '';
    _trackerKeyEdit.text = widget.trackerPublicId.isEmpty
        ? savedTracker.key
        : widget.trackerPublicId;
    _network = NetworkService(
      identity: widget.identity,
      identityService: widget.identityService,
      store: widget.store,
      trackerAddress: widget.trackerAddress,
      trackerPublicId: widget.trackerPublicId,
    );
    _log.add('ready');
    _refreshMessages();
    _sub = _network.events.listen((event) {
      if (!mounted) return;
      if (event.type == 'status') {
        setState(() {
          _status = event.detail;
          _log.add(event.detail);
          if (_log.length > 200) _log.removeRange(0, _log.length - 200);
        });
      } else if (event.type == 'message') {
        _refreshMessages();
      } else if (event.type == 'file_received') {
        final path = event.data?['path'];
        setState(() => _log.add('file received: $path'));
        _refreshMessages();
      } else if (event.type == 'file_offer') {
        final name = event.data?['name'];
        final from = event.data?['from'];
        setState(() => _log.add('file offer from ${_short(from?.toString() ?? '')}: $name'));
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
    _dmTarget.dispose();
    _trackerAddrEdit.dispose();
    _trackerKeyEdit.dispose();
    super.dispose();
  }

  void _refreshMessages() {
    final convId = _tab == 2 && _dmPeer == null ? null : _conversationId;
    final msgs =
        convId == null ? const <ChatMessage>[] : widget.store.messages(convId);
    setState(() => _messages = msgs);
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (_scroll.hasClients) {
        _scroll.jumpTo(_scroll.position.maxScrollExtent);
      }
    });
  }

  String _short(String id) => id.length > 12 ? '${id.substring(0, 12)}…' : id;

  void _appendLog(String line) {
    setState(() {
      _log.add(line);
      if (_log.length > 200) _log.removeRange(0, _log.length - 200);
    });
  }

  void _selectTab(int tab) {
    setState(() {
      _tab = tab;
      if (tab != 2) _dmPeer = null;
    });
    _refreshMessages();
  }

  void _openDm(String peerId) {
    setState(() {
      _tab = 2;
      _dmPeer = peerId;
    });
    _refreshMessages();
  }

  Future<void> _sendCurrent() async {
    final text = _input.text.trim();
    if (text.isEmpty) return;
    _input.clear();
    try {
      if (_tab == 2) {
        if (_dmPeer == null) {
          _appendLog('select a DM conversation first');
          return;
        }
        await _network.sendDmMessage(_dmPeer!, text);
      } else {
        await _network.sendGroupMessage(text, _channel);
      }
      _refreshMessages();
    } catch (e) {
      _appendLog('error: $e');
    }
    _focus.requestFocus();
  }

  Future<void> _pickAndSendFile() async {
    if (_tab != 2 || _dmPeer == null) {
      _appendLog('open a DM conversation to send a file');
      return;
    }
    final controller = TextEditingController();
    final path = await showDialog<String>(
      context: context,
      builder: (context) => AlertDialog(
        backgroundColor: T.panel,
        title: const Text('send file',
            style: TextStyle(color: T.fg, fontFamily: 'monospace')),
        content: TextField(
          controller: controller,
          style: const TextStyle(
              color: T.fg, fontFamily: 'monospace', fontSize: 13),
          cursorColor: T.green,
          decoration: const InputDecoration(
            labelText: 'file path on device',
            labelStyle: TextStyle(color: T.dim, fontFamily: 'monospace'),
            enabledBorder:
                OutlineInputBorder(borderSide: BorderSide(color: T.border)),
            focusedBorder:
                OutlineInputBorder(borderSide: BorderSide(color: T.accent)),
            filled: true,
            fillColor: T.bg,
          ),
        ),
        actions: [
          TextButton(
              onPressed: () => Navigator.pop(context),
              child: const Text('cancel',
                  style: TextStyle(color: T.dim, fontFamily: 'monospace'))),
          TextButton(
              onPressed: () => Navigator.pop(context, controller.text.trim()),
              child: const Text('send',
                  style: TextStyle(color: T.green, fontFamily: 'monospace'))),
        ],
      ),
    );
    if (path == null || path.isEmpty) return;
    try {
      await _network.sendFileOffer(_dmPeer!, path);
      _appendLog('file offer sent');
      _refreshMessages();
    } catch (e) {
      _appendLog('error: $e');
    }
  }

  Future<void> _startDmDialog() async {
    _dmTarget.clear();
    final target = await showDialog<String>(
      context: context,
      builder: (context) => AlertDialog(
        backgroundColor: T.panel,
        title: const Text('new dm',
            style: TextStyle(color: T.fg, fontFamily: 'monospace')),
        content: TextField(
          controller: _dmTarget,
          style: const TextStyle(
              color: T.fg, fontFamily: 'monospace', fontSize: 12),
          cursorColor: T.green,
          maxLines: 3,
          decoration: const InputDecoration(
            labelText: 'peer public id (base64)',
            labelStyle: TextStyle(color: T.dim, fontFamily: 'monospace'),
            enabledBorder:
                OutlineInputBorder(borderSide: BorderSide(color: T.border)),
            focusedBorder:
                OutlineInputBorder(borderSide: BorderSide(color: T.accent)),
            filled: true,
            fillColor: T.bg,
          ),
        ),
        actions: [
          TextButton(
              onPressed: () => Navigator.pop(context),
              child: const Text('cancel',
                  style: TextStyle(color: T.dim, fontFamily: 'monospace'))),
          TextButton(
            onPressed: () => Navigator.pop(context, _dmTarget.text.trim()),
            child: const Text('open',
                style: TextStyle(color: T.green, fontFamily: 'monospace')),
          ),
        ],
      ),
    );
    if (target == null || target.isEmpty) return;
    _openDm(target);
  }

  Future<void> _showPeerActions(String senderId, String senderName) async {
    if (senderId.isEmpty || senderId == widget.identity.publicId) return;
    final action = await showModalBottomSheet<String>(
      context: context,
      backgroundColor: T.panel,
      shape: const RoundedRectangleBorder(
        borderRadius: BorderRadius.vertical(top: Radius.circular(8)),
        side: BorderSide(color: T.border),
      ),
      builder: (context) {
        return SafeArea(
          child: Padding(
            padding: const EdgeInsets.fromLTRB(16, 14, 16, 10),
            child: Column(
              mainAxisSize: MainAxisSize.min,
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Text(senderName,
                    style: const TextStyle(
                        color: T.fg,
                        fontFamily: 'monospace',
                        fontSize: 14,
                        fontWeight: FontWeight.w600)),
                const SizedBox(height: 4),
                Text(_short(senderId),
                    style: const TextStyle(
                        color: T.dim, fontFamily: 'monospace', fontSize: 11)),
                const SizedBox(height: 12),
                ListTile(
                  dense: true,
                  contentPadding: EdgeInsets.zero,
                  leading:
                      const Icon(Icons.chat_bubble_outline, color: T.green, size: 18),
                  title: const Text('Send DM',
                      style: TextStyle(color: T.fg, fontFamily: 'monospace')),
                  onTap: () => Navigator.pop(context, 'dm'),
                ),
                ListTile(
                  dense: true,
                  contentPadding: EdgeInsets.zero,
                  leading: const Icon(Icons.copy, color: T.dim, size: 18),
                  title: const Text('Copy public ID',
                      style: TextStyle(color: T.fg, fontFamily: 'monospace')),
                  onTap: () => Navigator.pop(context, 'copy'),
                ),
              ],
            ),
          ),
        );
      },
    );
    if (action == 'dm') {
      _openDm(senderId);
    } else if (action == 'copy') {
      await Clipboard.setData(ClipboardData(text: senderId));
      _appendLog('copied public id');
    }
  }

  Future<void> _showInfo() async {
    String? formError;
    final updated = await showDialog<({String? address, String key})>(
      context: context,
      builder: (context) => StatefulBuilder(
        builder: (context, setDialogState) => AlertDialog(
          backgroundColor: T.panel,
          title: const Text('info',
              style: TextStyle(color: T.fg, fontFamily: 'monospace')),
          content: SizedBox(
            width: double.maxFinite,
            child: SingleChildScrollView(
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                mainAxisSize: MainAxisSize.min,
                children: [
                  _infoLine('status', _status),
                  _infoLine('name', widget.identity.displayName),
                  _infoLine('role', _network.role),
                  _infoLine('subnet', '${_network.subnet}/${_network.prefix}'),
                  _infoLine('broadcast', _network.broadcast),
                  _infoLine('supernode', _network.localSupernodeId ?? '-'),
                  _infoLine('tracker', widget.trackerAddress ?? '-'),
                  const SizedBox(height: 12),
                  const Text('change tracker',
                      style: TextStyle(
                          color: T.dim, fontFamily: 'monospace', fontSize: 11)),
                  const SizedBox(height: 6),
                  TextField(
                    controller: _trackerAddrEdit,
                    style: const TextStyle(
                        color: T.fg, fontFamily: 'monospace', fontSize: 12),
                    cursorColor: T.green,
                    decoration: const InputDecoration(
                      labelText: 'address ip:port (blank = discovery)',
                      labelStyle:
                          TextStyle(color: T.dim, fontFamily: 'monospace'),
                      enabledBorder:
                          OutlineInputBorder(borderSide: BorderSide(color: T.border)),
                      focusedBorder:
                          OutlineInputBorder(borderSide: BorderSide(color: T.accent)),
                      filled: true,
                      fillColor: T.bg,
                    ),
                  ),
                  const SizedBox(height: 8),
                  TextField(
                    controller: _trackerKeyEdit,
                    style: const TextStyle(
                        color: T.fg, fontFamily: 'monospace', fontSize: 11),
                    cursorColor: T.green,
                    maxLines: 3,
                    decoration: const InputDecoration(
                      labelText: 'tracker public key (base64)',
                      labelStyle:
                          TextStyle(color: T.dim, fontFamily: 'monospace'),
                      enabledBorder:
                          OutlineInputBorder(borderSide: BorderSide(color: T.border)),
                      focusedBorder:
                          OutlineInputBorder(borderSide: BorderSide(color: T.accent)),
                      filled: true,
                      fillColor: T.bg,
                    ),
                  ),
                  if (formError != null) ...[
                    const SizedBox(height: 6),
                    Text('! $formError',
                        style: const TextStyle(
                            color: T.red, fontFamily: 'monospace', fontSize: 11)),
                  ],
                  const SizedBox(height: 12),
                  const Text('public id',
                      style: TextStyle(
                          color: T.dim, fontFamily: 'monospace', fontSize: 11)),
                  const SizedBox(height: 4),
                  SelectableText(widget.identity.publicId,
                      style: const TextStyle(
                          color: T.fg, fontFamily: 'monospace', fontSize: 11)),
                  const SizedBox(height: 12),
                  const Text('recent activity',
                      style: TextStyle(
                          color: T.dim, fontFamily: 'monospace', fontSize: 11)),
                  const SizedBox(height: 4),
                  for (final line in _log.reversed.take(12).toList().reversed)
                    Padding(
                      padding: const EdgeInsets.only(bottom: 2),
                      child: Text(line,
                          style: const TextStyle(
                              color: T.dim,
                              fontFamily: 'monospace',
                              fontSize: 10)),
                    ),
                ],
              ),
            ),
          ),
          actions: [
            TextButton(
              onPressed: () async {
                final address = _trackerAddrEdit.text.trim();
                final key = _trackerKeyEdit.text.trim();
                final addressError = _validateTrackerAddress(address);
                final keyError = _validateTrackerKey(key);
                if (addressError != null || keyError != null) {
                  setDialogState(() => formError = addressError ?? keyError);
                  return;
                }
                final result = (
                  address: address.isEmpty ? null : address,
                  key: key,
                );
                await widget.store.setTrackerConfig(result.address, result.key);
                if (context.mounted) Navigator.pop(context, result);
              },
              child: const Text('save tracker',
                  style: TextStyle(color: T.green, fontFamily: 'monospace')),
            ),
            TextButton(
              onPressed: () async {
                await Clipboard.setData(
                    ClipboardData(text: widget.identity.publicId));
                if (context.mounted) Navigator.pop(context);
                _appendLog('copied public id');
              },
              child: const Text('copy id',
                  style: TextStyle(color: T.cyan, fontFamily: 'monospace')),
            ),
            TextButton(
                onPressed: () => Navigator.pop(context),
                child: const Text('close',
                    style: TextStyle(color: T.green, fontFamily: 'monospace'))),
          ],
        ),
      ),
    );
    if (updated == null || !mounted) return;
    await Navigator.of(context).pushReplacement(MaterialPageRoute(
      builder: (_) => ChatScreen(
        identity: widget.identity,
        identityService: widget.identityService,
        store: widget.store,
        trackerAddress: updated.address,
        trackerPublicId: updated.key,
      ),
    ));
  }

  String? _validateTrackerAddress(String value) {
    if (value.isEmpty) return null;
    final parts = value.split(':');
    if (parts.length != 2) return 'use ip:port';
    final port = int.tryParse(parts[1]);
    if (parts[0].isEmpty || port == null || port < 1 || port > 65535) {
      return 'use ip:port';
    }
    return null;
  }

  String? _validateTrackerKey(String value) {
    if (value.isEmpty) return 'tracker public key is required';
    try {
      if (base64Decode(value).length != 32) {
        return 'key must be 32 bytes of base64';
      }
    } catch (_) {
      return 'key must be valid base64';
    }
    return null;
  }

  Widget _infoLine(String label, String value) {
    return Padding(
      padding: const EdgeInsets.only(bottom: 6),
      child: SelectableText.rich(
        TextSpan(children: [
          TextSpan(
              text: '$label: ',
              style: const TextStyle(
                  color: T.dim, fontFamily: 'monospace', fontSize: 12)),
          TextSpan(
              text: value,
              style: const TextStyle(
                  color: T.fg, fontFamily: 'monospace', fontSize: 12)),
        ]),
      ),
    );
  }

  @override
  Widget build(BuildContext context) {
    final canSend = _tab != 2 || _dmPeer != null;
    return Scaffold(
      backgroundColor: T.bg,
      body: SafeArea(
        child: Column(
          children: [
            _buildHeader(),
            _buildTabs(),
            Expanded(
                child: _tab == 2 && _dmPeer == null
                    ? _buildDmList()
                    : _buildMessages()),
            _buildComposer(canSend),
          ],
        ),
      ),
    );
  }

  Widget _buildHeader() {
    return Container(
      width: double.infinity,
      padding: const EdgeInsets.fromLTRB(12, 8, 8, 8),
      decoration: const BoxDecoration(
        color: T.bg2,
        border: Border(bottom: BorderSide(color: T.border)),
      ),
      child: Row(
        children: [
          if (_tab == 2 && _dmPeer != null)
            IconButton(
              onPressed: () {
                setState(() => _dmPeer = null);
                _refreshMessages();
              },
              icon: const Icon(Icons.arrow_back, color: T.dim, size: 18),
              padding: EdgeInsets.zero,
              constraints: const BoxConstraints(minWidth: 32, minHeight: 32),
              tooltip: 'Back to DMs',
            ),
          const SizedBox(width: 8),
          Expanded(
            child: Text(
              _title,
              style: const TextStyle(color: T.fg, fontFamily: 'monospace', fontSize: 13),
              overflow: TextOverflow.ellipsis,
            ),
          ),
          Container(
            width: 8,
            height: 8,
            margin: const EdgeInsets.only(right: 6),
            decoration: BoxDecoration(
              color: _status == 'starting' ? T.red : T.green,
              borderRadius: BorderRadius.circular(4),
            ),
          ),
          IconButton(
            onPressed: _showInfo,
            icon: const Icon(Icons.info_outline, color: T.dim, size: 18),
            padding: EdgeInsets.zero,
            constraints: const BoxConstraints(minWidth: 36, minHeight: 36),
            tooltip: 'Info',
          ),
        ],
      ),
    );
  }

  Widget _buildTabs() {
    Widget tab(String label, int index) {
      final active = _tab == index;
      return Expanded(
        child: InkWell(
          onTap: () => _selectTab(index),
          child: Container(
            padding: const EdgeInsets.symmetric(vertical: 10),
            decoration: BoxDecoration(
              color: active ? T.panel : T.bg2,
              border: Border(
                bottom: BorderSide(
                    color: active ? T.accent : T.border, width: active ? 2 : 1),
                right:
                    index < 2 ? const BorderSide(color: T.border) : BorderSide.none,
              ),
            ),
            child: Text(
              label,
              textAlign: TextAlign.center,
              style: TextStyle(
                color: active ? T.fg : T.dim,
                fontFamily: 'monospace',
                fontSize: 12,
                fontWeight: active ? FontWeight.w600 : FontWeight.w400,
              ),
            ),
          ),
        ),
      );
    }

    return Row(children: [tab('vlan', 0), tab('university', 1), tab('dms', 2)]);
  }

  Widget _buildDmList() {
    final conversations =
        widget.store.conversations().where((c) => c.kind == 'dm').toList();
    return Column(
      children: [
        Padding(
          padding: const EdgeInsets.fromLTRB(12, 10, 12, 8),
          child: Row(
            children: [
              const Expanded(
                child: Text('direct messages',
                    style: TextStyle(
                        color: T.dim, fontFamily: 'monospace', fontSize: 12)),
              ),
              TextButton(
                onPressed: _startDmDialog,
                style: TextButton.styleFrom(
                  foregroundColor: T.green,
                  side: const BorderSide(color: T.border),
                  padding:
                      const EdgeInsets.symmetric(horizontal: 10, vertical: 8),
                  minimumSize: Size.zero,
                  tapTargetSize: MaterialTapTargetSize.shrinkWrap,
                ),
                child: const Text('new dm',
                    style: TextStyle(fontFamily: 'monospace', fontSize: 12)),
              ),
            ],
          ),
        ),
        const Divider(color: T.border, height: 1),
        Expanded(
          child: conversations.isEmpty
              ? Center(
                  child: Padding(
                    padding: const EdgeInsets.all(24),
                    child: Text(
                      'No DM conversations yet.\nTap "new dm" and paste a peer public ID,\nor tap a username in chat.',
                      textAlign: TextAlign.center,
                      style: const TextStyle(
                          color: T.dim, fontFamily: 'monospace', fontSize: 12, height: 1.5),
                    ),
                  ),
                )
              : ListView.separated(
                  itemCount: conversations.length,
                  separatorBuilder: (context, index) =>
                      const Divider(color: T.border, height: 1),
                  itemBuilder: (context, index) {
                    final conv = conversations[index];
                    final peer = widget.store.peer(conv.peerId);
                    final label = (peer?.displayName.isNotEmpty == true)
                        ? peer!.displayName
                        : _short(conv.peerId);
                    return ListTile(
                      dense: true,
                      tileColor: T.bg,
                      title: Text(label,
                          style: const TextStyle(
                              color: T.fg,
                              fontFamily: 'monospace',
                              fontSize: 13)),
                      subtitle: Text('${_short(conv.peerId)}  ·  ${conv.state}',
                          style: const TextStyle(
                              color: T.dim,
                              fontFamily: 'monospace',
                              fontSize: 11)),
                      trailing: const Icon(Icons.chevron_right,
                          color: T.dim, size: 16),
                      onTap: () => _openDm(conv.peerId),
                    );
                  },
                ),
        ),
      ],
    );
  }

  Widget _buildMessages() {
    return Container(
      color: T.bg,
      child: _messages.isEmpty
          ? Center(
              child: Padding(
                padding: const EdgeInsets.all(24),
                child: Text(
                  _tab == 2
                      ? 'No messages yet. Say hello.'
                      : 'No messages in $_title yet.',
                  style: const TextStyle(
                      color: T.dim, fontFamily: 'monospace', fontSize: 12),
                ),
              ),
            )
          : ListView.builder(
              controller: _scroll,
              padding: const EdgeInsets.fromLTRB(12, 10, 12, 12),
              itemCount: _messages.length,
              itemBuilder: (context, index) => _messageLine(_messages[index]),
            ),
    );
  }

  Widget _buildComposer(bool canSend) {
    final hint = _tab == 2
        ? (_dmPeer == null ? 'open a conversation to message' : 'message')
        : 'message $_title';
    return Container(
      padding: const EdgeInsets.fromLTRB(10, 8, 10, 10),
      decoration: const BoxDecoration(
        color: T.bg2,
        border: Border(top: BorderSide(color: T.border)),
      ),
      child: SafeArea(
        top: false,
        child: Row(
          crossAxisAlignment: CrossAxisAlignment.end,
          children: [
            if (_tab == 2 && _dmPeer != null)
              IconButton(
                onPressed: _pickAndSendFile,
                icon: const Icon(Icons.attach_file, color: T.dim, size: 20),
                padding: EdgeInsets.zero,
                constraints: const BoxConstraints(minWidth: 36, minHeight: 40),
                tooltip: 'Send file',
              ),
            Expanded(
              child: Container(
                padding: const EdgeInsets.symmetric(horizontal: 10),
                decoration: BoxDecoration(
                  color: T.bg,
                  border: Border.all(color: T.border),
                  borderRadius: BorderRadius.circular(4),
                ),
                child: TextField(
                  controller: _input,
                  focusNode: _focus,
                  enabled: canSend,
                  style: const TextStyle(
                      color: T.fg, fontFamily: 'monospace', fontSize: 13),
                  cursorColor: T.green,
                  minLines: 1,
                  maxLines: 4,
                  decoration: InputDecoration(
                    isDense: true,
                    border: InputBorder.none,
                    hintText: hint,
                    hintStyle: const TextStyle(
                        color: T.dim, fontFamily: 'monospace', fontSize: 13),
                    contentPadding: const EdgeInsets.symmetric(vertical: 10),
                  ),
                  textInputAction: TextInputAction.send,
                  onSubmitted: (_) => _sendCurrent(),
                ),
              ),
            ),
            const SizedBox(width: 8),
            SizedBox(
              height: 40,
              child: TextButton(
                onPressed: canSend ? _sendCurrent : null,
                style: TextButton.styleFrom(
                  foregroundColor: T.green,
                  disabledForegroundColor: T.dim,
                  padding: const EdgeInsets.symmetric(horizontal: 14),
                  minimumSize: Size.zero,
                  tapTargetSize: MaterialTapTargetSize.shrinkWrap,
                  side: const BorderSide(color: T.border),
                  backgroundColor: T.panel,
                  shape: RoundedRectangleBorder(
                      borderRadius: BorderRadius.circular(4)),
                ),
                child: const Text('send',
                    style: TextStyle(fontFamily: 'monospace', fontSize: 12)),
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
    final canDm = !mine && m.senderId.isNotEmpty;

    return Padding(
      padding: const EdgeInsets.only(bottom: 8),
      child: Row(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          SizedBox(
            width: 42,
            child: Text(ts,
                style: const TextStyle(
                    color: T.dim, fontFamily: 'monospace', fontSize: 10)),
          ),
          Expanded(
            child: SelectableText.rich(
              TextSpan(children: [
                WidgetSpan(
                  alignment: PlaceholderAlignment.baseline,
                  baseline: TextBaseline.alphabetic,
                  child: canDm
                      ? InkWell(
                          onTap: () => _showPeerActions(m.senderId, m.senderName),
                          borderRadius: BorderRadius.circular(2),
                          child: Padding(
                            padding: const EdgeInsets.symmetric(horizontal: 1),
                            child: Text(name,
                                style: TextStyle(
                                    color: nameColor,
                                    fontFamily: 'monospace',
                                    fontSize: 12,
                                    fontWeight: FontWeight.w600,
                                    decoration: TextDecoration.underline,
                                    decorationColor: T.border)),
                          ),
                        )
                      : Text(name,
                          style: TextStyle(
                              color: nameColor,
                              fontFamily: 'monospace',
                              fontSize: 12,
                              fontWeight: FontWeight.w600)),
                ),
                const TextSpan(
                    text: '  ',
                    style:
                        TextStyle(color: T.dim, fontFamily: 'monospace', fontSize: 12)),
                TextSpan(
                    text: m.content,
                    style: const TextStyle(
                        color: T.fg,
                        fontFamily: 'monospace',
                        fontSize: 12,
                        height: 1.4)),
                if (state.isNotEmpty)
                  TextSpan(
                      text: state,
                      style: const TextStyle(
                          color: T.magenta,
                          fontFamily: 'monospace',
                          fontSize: 10)),
              ]),
            ),
          ),
        ],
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
