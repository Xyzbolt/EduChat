import 'dart:async';
import 'dart:convert';
import 'dart:io';

import 'package:cryptography/cryptography.dart';
import 'package:uuid/uuid.dart';

import '../models/message.dart';
import 'canonical_json.dart';
import 'constants.dart' as c;
import 'identity_service.dart';
import 'store_service.dart';

class NetworkEvent {
  final String type;
  final String detail;
  final ChatMessage? message;
  final Map<String, Object?>? data;

  const NetworkEvent.status(this.detail)
      : type = 'status',
        message = null,
        data = null;
  const NetworkEvent.message(this.message)
      : type = 'message',
        detail = '',
        data = null;
  const NetworkEvent.data(this.type, this.data) : detail = '', message = null;
}

class NetworkService {
  final Identity identity;
  final IdentityService identityService;
  final StoreService store;
  final String? trackerAddress;
  final String trackerPublicId;
  final int port;

  RawDatagramSocket? _udp;
  final _events = StreamController<NetworkEvent>.broadcast();
  final _uuid = const Uuid();
  final Ed25519 _ed25519 = Ed25519();
  Timer? _registerTimer;
  bool _running = false;

  String subnet = '';
  int prefix = 0;
  String broadcast = '';
  String role = 'user';

  NetworkService({
    required this.identity,
    required this.identityService,
    required this.store,
    required this.trackerPublicId,
    this.trackerAddress,
    this.port = c.udpChatPort,
  });

  Stream<NetworkEvent> get events => _events.stream;
  String get publicId => identity.publicId;

  Future<void> start() async {
    if (_running) return;
    _running = true;
    _events.add(const NetworkEvent.status('starting'));
    final iface = await _discoverInterface();
    subnet = iface.subnet;
    prefix = iface.prefix;
    broadcast = iface.broadcast;
    _udp = await RawDatagramSocket.bind(InternetAddress.anyIPv4, port, reuseAddress: true, reusePort: true);
    _udp!.broadcastEnabled = true;
    _udp!.listen(_onDatagram);
    _events.add(NetworkEvent.status('bound to ${iface.localIp}:$port'));
    _scheduleRegister();
  }

  Future<void> stop() async {
    _running = false;
    _registerTimer?.cancel();
    _udp?.close();
    _udp = null;
  }

  void _scheduleRegister() {
    _registerTimer?.cancel();
    if (!_running) return;
    _doRegister();
    _registerTimer = Timer.periodic(const Duration(seconds: 10), (_) => _doRegister());
  }

  Future<_Iface> _discoverInterface() async {
    final interfaces = await NetworkInterface.list(type: InternetAddressType.IPv4, includeLinkLocal: false);
    for (final iface in interfaces) {
      for (final addr in iface.addresses) {
        if (addr.isLoopback) continue;
        final ip = addr.address;
        final pfx = addr.prefixLength;
        final parts = ip.split('.').map(int.parse).toList();
        if (parts.length != 4) continue;
        final ipInt = (parts[0] << 24) | (parts[1] << 16) | (parts[2] << 8) | parts[3];
        final mask = pfx == 0 ? 0 : (0xFFFFFFFF << (32 - pfx)) & 0xFFFFFFFF;
        final netInt = ipInt & mask;
        final bcastInt = netInt | (~mask & 0xFFFFFFFF);
        String fmt(int v) => '${(v >> 24) & 0xFF}.${(v >> 16) & 0xFF}.${(v >> 8) & 0xFF}.${v & 0xFF}';
        return _Iface(localIp: ip, subnet: fmt(netInt), prefix: pfx, broadcast: fmt(bcastInt));
      }
    }
    return _Iface(localIp: '127.0.0.1', subnet: '127.0.0.0', prefix: 8, broadcast: '127.255.255.255');
  }

  void _onDatagram(RawSocketEvent event) {
    if (event != RawSocketEvent.read) return;
    final socket = _udp;
    if (socket == null) return;
    while (true) {
      final dg = socket.receive();
      if (dg == null) break;
      _handlePacket(dg.data, dg.address.address, dg.port);
    }
  }

  Future<void> _handlePacket(List<int> data, String sourceIp, int sourcePort) async {
    if (data.length > c.maxUdpDatagram) return;
    Map<String, Object?> packet;
    try {
      final decoded = CanonicalJson.decodeBytes(data);
      if (decoded is! Map<String, Object?>) return;
      packet = decoded;
    } catch (_) {
      return;
    }

    // tracker responses are verified separately in a full impl; for now accept minimal flow
    final type = packet['message_type'];
    if (type == 'connection-challenge') {
      await _handleChallenge(packet, sourceIp, sourcePort);
      return;
    }
    if (type == 'connection-response') {
      _handleConnectionResponse(packet);
      return;
    }
    if (type == 'group-message') {
      await _handleGroupMessage(packet, sourceIp);
      return;
    }
  }

  Future<void> _handleGroupMessage(Map<String, Object?> packet, String sourceIp) async {
    // basic subnet guard
    if (!_inSubnet(sourceIp)) return;
    // verify signature
    final ok = await _verifySignature(packet);
    if (!ok) return;
    final message = ChatMessage(
      id: packet['message_id'] as String? ?? '',
      channel: packet['channel'] as String? ?? 'vlan',
      senderId: packet['public_id'] as String? ?? '',
      senderName: packet['display_name'] as String? ?? 'Unknown',
      content: packet['text'] as String? ?? '',
      timestampMs: (packet['timestamp_ms'] as num?)?.toInt() ?? 0,
      senderSeq: (packet['seq'] as num?)?.toInt() ?? 0,
      isOutgoing: packet['public_id'] == identity.publicId,
      state: 'received',
    );
    final added = await store.addMessage(message);
    if (added) _events.add(NetworkEvent.message(message));
  }

  bool _inSubnet(String ip) {
    try {
      final parts = ip.split('.').map(int.parse).toList();
      final ipInt = (parts[0] << 24) | (parts[1] << 16) | (parts[2] << 8) | parts[3];
      final subParts = subnet.split('.').map(int.parse).toList();
      final subInt = (subParts[0] << 24) | (subParts[1] << 16) | (subParts[2] << 8) | subParts[3];
      final mask = prefix == 0 ? 0 : (0xFFFFFFFF << (32 - prefix)) & 0xFFFFFFFF;
      return (ipInt & mask) == (subInt & mask);
    } catch (_) {
      return false;
    }
  }

  Future<void> _handleChallenge(Map<String, Object?> packet, String sourceIp, int sourcePort) async {
    final challenge = packet['challenge'];
    final nonce = packet['request_nonce'];
    if (challenge is! String || nonce is! String) return;
    final confirm = await _buildBase(
      type: 'connection-confirm',
      extra: {
        'request_nonce': nonce,
        'challenge': challenge,
        'subnet': subnet,
        'prefix': prefix,
        'encryption_key': base64Encode(identity.encryption.publicKey.bytes),
        'display_name': identity.displayName,
        'listening_port': port,
      },
      withSeq: true,
    );
    _send(confirm, InternetAddress(sourceIp), sourcePort);
  }

  void _handleConnectionResponse(Map<String, Object?> packet) {
    final accepted = packet['accepted'] == true;
    if (!accepted) {
      _events.add(NetworkEvent.status('registration rejected: ${packet['reason']}'));
      return;
    }
    role = packet['role'] as String? ?? 'user';
    _events.add(const NetworkEvent.status('registered'));
  }

  Future<void> _doRegister() async {
    if (!_running || trackerAddress == null) {
      _events.add(const NetworkEvent.status('no tracker configured'));
      return;
    }
    final parts = trackerAddress!.split(':');
    final host = parts[0];
    final tport = parts.length > 1 ? int.parse(parts[1]) : c.udpTrackerPort;
    final request = await _buildBase(
      type: 'connection-request',
      extra: {
        'request_nonce': _uuid.v4(),
        'subnet': subnet,
        'prefix': prefix,
        'encryption_key': base64Encode(identity.encryption.publicKey.bytes),
        'display_name': identity.displayName,
        'listening_port': port,
      },
      withSeq: true,
    );
    _send(request, InternetAddress(host), tport);
  }

  Future<void> sendGroupMessage(String text, String channel) async {
    final textBytes = utf8.encode(text);
    if (text.isEmpty || textBytes.length > c.groupTextMax) {
      throw const FormatException('message must be 1-350 UTF-8 bytes');
    }
    final nameBytes = utf8.encode(identity.displayName);
    if (nameBytes.length > c.displayNameMax) {
      throw const FormatException('display name too long');
    }
    final message = ChatMessage(
      id: _uuid.v4(),
      channel: channel,
      senderId: identity.publicId,
      senderName: identity.displayName,
      content: text,
      timestampMs: DateTime.now().millisecondsSinceEpoch,
      senderSeq: await identityService.nextSeq(identity),
      isOutgoing: true,
      state: 'sent',
    );
    final packet = await _buildBase(
      type: 'group-message',
      extra: {
        'message_id': message.id,
        'channel': message.channel,
        'text': message.content,
        'display_name': message.senderName,
      },
      withSeq: false,
      fixedSeq: message.senderSeq,
      fixedTimestamp: message.timestampMs,
    );
    final bytes = CanonicalJson.encodeBytes(packet);
    if (bytes.length > c.groupMessageMax) {
      throw const FormatException('serialized group message exceeds 800 bytes');
    }
    await store.addMessage(message);
    _events.add(NetworkEvent.message(message));
    _udp?.send(bytes, InternetAddress(broadcast), port);
  }

  Future<Map<String, Object?>> _buildBase({
    required String type,
    required Map<String, Object?> extra,
    required bool withSeq,
    int? fixedSeq,
    int? fixedTimestamp,
  }) async {
    final seq = fixedSeq ?? (withSeq ? await identityService.nextSeq(identity) : identity.seq);
    final packet = <String, Object?>{
      'application': c.application,
      'version': c.wireVersion,
      'message_type': type,
      'message_id': _uuid.v4(),
      'public_id': identity.publicId,
      'timestamp_ms': fixedTimestamp ?? DateTime.now().millisecondsSinceEpoch,
      'seq': seq,
      ...extra,
    };
    final sig = await _sign(packet);
    packet['signature'] = sig;
    return packet;
  }

  Future<String> _sign(Map<String, Object?> packet) async {
    final unsigned = Map<String, Object?>.from(packet)..remove('signature');
    final bytes = CanonicalJson.encodeBytes(unsigned);
    final sig = await _ed25519.sign(bytes, keyPair: identity.signing);
    return base64Encode(sig.bytes);
  }

  Future<bool> _verifySignature(Map<String, Object?> packet) async {
    try {
      final sig = packet['signature'];
      final pk = packet['public_id'];
      if (sig is! String || pk is! String) return false;
      final unsigned = Map<String, Object?>.from(packet)..remove('signature');
      final bytes = CanonicalJson.encodeBytes(unsigned);
      final publicKey = SimplePublicKey(base64Decode(pk), type: KeyPairType.ed25519);
      return await _ed25519.verify(bytes, signature: Signature(base64Decode(sig), publicKey: publicKey));
    } catch (_) {
      return false;
    }
  }

  void _send(Map<String, Object?> packet, InternetAddress address, int port) {
    final bytes = CanonicalJson.encodeBytes(packet);
    if (bytes.length > c.maxUdpDatagram) {
      throw const FormatException('packet exceeds UDP limit');
    }
    _udp?.send(bytes, address, port);
  }
}

class _Iface {
  final String localIp;
  final String subnet;
  final int prefix;
  final String broadcast;
  _Iface({required this.localIp, required this.subnet, required this.prefix, required this.broadcast});
}
