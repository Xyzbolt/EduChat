import 'dart:async';
import 'dart:convert';
import 'dart:io';
import 'dart:typed_data';

import 'package:cryptography/cryptography.dart';
import 'package:uuid/uuid.dart';
import 'package:path_provider/path_provider.dart';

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
  final int tcpPort;

  RawDatagramSocket? _udp;
  ServerSocket? _tcpServer;
  final _events = StreamController<NetworkEvent>.broadcast();
  final _uuid = const Uuid();
  final Ed25519 _ed25519 = Ed25519();
  final X25519 _x25519 = X25519();
  final Xchacha20 _xchacha = Xchacha20.poly1305Aead();
  bool _running = false;
  String? _registrationNonce;
  final Map<String, StreamController<Map<String, Object?>>> _pending = {};
  final Map<String, Map<String, Object?>> _fileOffers = {}; // file_id -> offer
  final Map<String, ({int highest, BigInt bitmap})> _replay = {};

  String subnet = '';
  int prefix = 0;
  String broadcast = '';
  String role = 'user';
  String? localSupernodeId;
  int mapEpoch = 0;
  int trackerBootId = 0;

  NetworkService({
    required this.identity,
    required this.identityService,
    required this.store,
    required this.trackerPublicId,
    this.trackerAddress,
    this.port = c.udpChatPort,
    this.tcpPort = c.tcpBulkPort,
  });

  Stream<NetworkEvent> get events => _events.stream;
  String get publicId => identity.publicId;
  String get displayName => identity.displayName;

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
    _tcpServer = await ServerSocket.bind(InternetAddress.anyIPv4, tcpPort, shared: true);
    _tcpServer!.listen(_handleTcpClient);
    _events.add(NetworkEvent.status('bound ${iface.localIp}:$port tcp:$tcpPort'));
    _scheduleRegister();
  }

  Future<void> stop() async {
    _running = false;
    _udp?.close();
    _udp = null;
    await _tcpServer?.close();
    _tcpServer = null;
  }

  void _scheduleRegister() {
    if (!_running) return;
    unawaited(_doRegister());
  }

  Future<void> reconnect() => _doRegister();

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
    final type = packet['message_type'];
    if (type is! String) return;

    const trackerTypes = {
      'connection-challenge',
      'connection-response',
      'lookup-response',
      'registry-full',
      'tracker-reset',
      'supernode-update',
    };
    if (trackerTypes.contains(type)) {
      if (packet['public_id'] != trackerPublicId) return;
      if (!await _verifySignatureWithPublicKey(packet, trackerPublicId)) return;
    } else {
      if (!await _verifySignature(packet)) return;
      if (!_acceptSeq(packet)) return;
    }

    // Deliver responses by request_nonce. Callers own waiter cleanup so that
    // a registration can consume a challenge and then wait for its response.
    final nonce = packet['request_nonce'];
    if (nonce is String) {
      final controller = _pending[nonce];
      if (controller != null && !controller.isClosed) controller.add(packet);
    }

    switch (type) {
      case 'connection-challenge':
      case 'connection-response':
      case 'registry-full':
      case 'lookup-response':
        return; // Correlated by request_nonce in the waiting caller.
      case 'tracker-reset':
        await _handleTrackerReset(packet);
        return;
      case 'supernode-update':
        _handleSupernodeUpdate(packet);
        return;
      case 'group-message':
        await _handleGroupMessage(packet, sourceIp);
        return;
      case 'presence-request':
        await _handlePresenceRequest(packet, sourceIp, sourcePort);
        return;
      case 'presence-response':
        // handled by waiter
        return;
      case 'dm-request':
        await _handleDmRequest(packet, sourceIp, sourcePort);
        return;
      case 'dm-response':
        await _handleDmResponse(packet, sourceIp, sourcePort);
        return;
      case 'dm-message':
        await _handleDmMessage(packet, sourceIp, sourcePort);
        return;
      case 'dm-ack':
        await _handleDmAck(packet);
        return;
      case 'file-offer':
        await _handleFileOffer(packet, sourceIp, sourcePort);
        return;
      case 'file-accept':
        await _handleFileAccept(packet, sourceIp, sourcePort);
        return;
      case 'file-decline':
        await _handleFileDecline(packet);
        return;
      default:
        return;
    }
  }

  void _openWaiter(String nonce) {
    final existing = _pending.remove(nonce);
    existing?.close();
    _pending[nonce] = StreamController<Map<String, Object?>>();
  }

  Future<Map<String, Object?>> _nextResponse(String nonce, Duration timeout) {
    final controller = _pending[nonce];
    if (controller == null) throw StateError('no waiter for $nonce');
    return controller.stream.first.timeout(timeout);
  }

  void _closeWaiter(String nonce) {
    final controller = _pending.remove(nonce);
    controller?.close();
  }

  bool _acceptSeq(Map<String, Object?> packet) {
    final sender = packet['public_id'];
    final seq = packet['seq'];
    if (sender is! String || seq is! int || seq < 1 || seq > 0xFFFFFFFF) return false;
    final state = _replay[sender];
    if (state == null) {
      _replay[sender] = (highest: seq, bitmap: BigInt.one);
      return true;
    }
    if (seq > state.highest) {
      final shift = seq - state.highest;
      final bitmap = shift >= 64
          ? BigInt.one
          : ((state.bitmap << shift) | BigInt.one) & ((BigInt.one << 64) - BigInt.one);
      _replay[sender] = (highest: seq, bitmap: bitmap);
      return true;
    }
    final offset = state.highest - seq;
    if (offset >= 64) return false;
    final bit = BigInt.one << offset;
    if ((state.bitmap & bit) != BigInt.zero) return false;
    _replay[sender] = (highest: state.highest, bitmap: state.bitmap | bit);
    return true;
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

  Future<void> _handleTrackerReset(Map<String, Object?> packet) async {
    final bootId = (packet['tracker_boot_id'] as num?)?.toInt();
    if (bootId == null || bootId == trackerBootId) return;
    trackerBootId = bootId;
    mapEpoch = 0;
    _events.add(NetworkEvent.status('tracker reset: boot $bootId'));
    await reconnect();
  }

  void _handleSupernodeUpdate(Map<String, Object?> packet) {
    final bootId = (packet['tracker_boot_id'] as num?)?.toInt();
    final epoch = (packet['map_epoch'] as num?)?.toInt();
    if (bootId == null || epoch == null) return;
    if (bootId == trackerBootId && epoch <= mapEpoch) return;
    trackerBootId = bootId;
    mapEpoch = epoch;
    final entries = packet['entries'];
    if (entries is! Map || role == 'supernode') return;
    final entry = entries[subnet];
    if (entry is! Map) return;
    final publicId = entry['public_id'];
    if (publicId is String) localSupernodeId = publicId;
  }

  Future<void> _doRegister() async {
    if (!_running || trackerAddress == null) {
      _events.add(const NetworkEvent.status('no tracker configured'));
      return;
    }
    final parts = trackerAddress!.split(':');
    final host = parts[0];
    final tport = parts.length > 1 ? int.parse(parts[1]) : c.udpTrackerPort;
    final endpoint = InternetAddress(host);
    final nonce = _uuid.v4();
    _registrationNonce = nonce;
    _openWaiter(nonce);
    try {
      final request = await _buildBase(
        type: 'connection-request',
        extra: {'request_nonce': nonce},
        withSeq: true,
      );
      _send(request, endpoint, tport);
      final challenge = await _nextResponse(nonce, const Duration(seconds: 4));
      if (challenge['message_type'] != 'connection-challenge' ||
          challenge['request_nonce'] != nonce) {
        throw const FormatException('invalid challenge');
      }
      final challengeValue = challenge['challenge'];
      if (challengeValue is! String) throw const FormatException('invalid challenge');
      final trackerBoot = (challenge['tracker_boot_id'] as num?)?.toInt();
      if (trackerBoot != null && trackerBoot != trackerBootId) mapEpoch = 0;
      if (trackerBoot != null) trackerBootId = trackerBoot;
      final challengeEpoch = (challenge['map_epoch'] as num?)?.toInt();
      if (challengeEpoch != null) mapEpoch = challengeEpoch;

      final confirm = await _buildBase(
        type: 'connection-confirm',
        extra: {
          'request_nonce': nonce,
          'challenge': challengeValue,
          'encryption_key': base64Encode(identity.encryptionPublicBytes),
          'subnet': subnet,
          'prefix': prefix,
          'listen_port': port,
        },
        withSeq: true,
      );
      _send(confirm, endpoint, tport);

      Map<String, Object?> response;
      try {
        response = await _nextResponse(nonce, const Duration(seconds: 2));
      } catch (_) {
        // One identical retry is safe because the tracker caches confirm responses.
        _send(confirm, endpoint, tport);
        response = await _nextResponse(nonce, const Duration(seconds: 2));
      }
      if (response['request_nonce'] != nonce) {
        throw const FormatException('invalid registration response');
      }
      if (response['message_type'] == 'registry-full') {
        final reason = response['reason'] as String? ?? 'unknown';
        final delay = (response['retry_after_ms'] as num?)?.toInt() ?? c.registryRetryMs;
        _events.add(NetworkEvent.status('network busy: $reason; retry in ${delay}ms'));
        Timer(Duration(milliseconds: delay), () => unawaited(reconnect()));
        return;
      }
      if (response['message_type'] != 'connection-response') {
        throw const FormatException('unexpected registration response');
      }
      _applyRegistration(response);
    } catch (e) {
      _events.add(NetworkEvent.status('registration failed: $e'));
    } finally {
      _closeWaiter(nonce);
      if (_registrationNonce == nonce) _registrationNonce = null;
    }
  }

  void _applyRegistration(Map<String, Object?> packet) {
    final assignedRole = packet['role'];
    final assignedSubnet = packet['subnet'];
    if (assignedRole is! String ||
        !const {'user', 'supernode'}.contains(assignedRole) ||
        assignedSubnet is! String) {
      throw const FormatException('invalid registration response');
    }
    role = assignedRole;
    subnet = assignedSubnet;
    final bootId = (packet['tracker_boot_id'] as num?)?.toInt();
    if (bootId != null && bootId != trackerBootId) mapEpoch = 0;
    if (bootId != null) trackerBootId = bootId;
    final epoch = (packet['map_epoch'] as num?)?.toInt();
    if (epoch != null) mapEpoch = epoch;
    final local = packet['local_supernode'];
    localSupernodeId = local is Map ? local['public_id'] as String? : null;
    _events.add(NetworkEvent.status('registered as $role'));
  }

  // ---------- group messages ----------
  Future<void> sendGroupMessage(String text, String channel) async {
    final textBytes = utf8.encode(text);
    if (text.isEmpty || textBytes.length > c.groupTextMax) {
      throw const FormatException('message must be 1-350 UTF-8 bytes');
    }
    final nameBytes = utf8.encode(identity.displayName);
    if (nameBytes.length > c.displayNameMax) {
      throw const FormatException('display name too long');
    }
    final ts = DateTime.now().millisecondsSinceEpoch;
    final seq = await identityService.nextSeq(identity);
    final message = ChatMessage(
      id: _uuid.v4(),
      conversationId: channel,
      senderId: identity.publicId,
      senderName: identity.displayName,
      content: text,
      timestampMs: ts,
      senderSeq: seq,
      isOutgoing: true,
      state: 'sent',
      kind: 'text',
    );
    final packet = await _buildBase(
      type: 'group-message',
      extra: {
        'message_id': message.id,
        'channel': channel,
        'message': message.content,
        'display_name': message.senderName,
      },
      withSeq: false,
      fixedSeq: message.senderSeq,
      fixedTimestamp: message.timestampMs,
      fixedMessageId: message.id,
    );
    final bytes = CanonicalJson.encodeBytes(packet);
    if (bytes.length > c.groupMessageMax) {
      throw const FormatException('serialized group message exceeds 800 bytes');
    }
    await store.addMessage(message);
    _events.add(NetworkEvent.message(message));
    _udp?.send(bytes, InternetAddress(broadcast), port);
  }

  Future<void> _handleGroupMessage(Map<String, Object?> packet, String sourceIp) async {
    if (!_inSubnet(sourceIp)) return;
    final ok = await _verifySignature(packet);
    if (!ok) return;
    final msgId = packet['message_id'];
    if (msgId is! String) return;
    if (store.hasSeen(msgId)) return;
    await store.markSeen(msgId);
    final message = ChatMessage(
      id: msgId,
      conversationId: (packet['channel'] as String?) ?? 'vlan',
      senderId: (packet['public_id'] as String?) ?? '',
      senderName: (packet['display_name'] as String?) ?? 'Unknown',
      content: (packet['message'] as String?) ?? '',
      timestampMs: (packet['timestamp_ms'] as num?)?.toInt() ?? 0,
      senderSeq: (packet['seq'] as num?)?.toInt() ?? 0,
      isOutgoing: packet['public_id'] == identity.publicId,
      state: 'received',
      kind: 'text',
    );
    final added = await store.addMessage(message);
    if (added) _events.add(NetworkEvent.message(message));
  }

  // ---------- presence / lookup ----------
  Future<bool> _sendPresence(String peerId, String address) async {
    final parts = address.split(':');
    final host = parts[0];
    final p = parts.length > 1 ? int.parse(parts[1]) : c.udpChatPort;
    final nonce = _uuid.v4();
    final packet = await _buildBase(
      type: 'presence-request',
      extra: {'target_id': peerId, 'request_nonce': nonce},
      withSeq: true,
    );
    _openWaiter(nonce);
    _send(packet, InternetAddress(host), p);
    try {
      final resp = await _nextResponse(nonce, const Duration(milliseconds: c.presenceTimeoutMs));
      if (!await _verifySignature(resp)) return false;
      return resp['public_id'] == peerId &&
          resp['target_id'] == peerId &&
          resp['request_nonce'] == nonce;
    } catch (_) {
      return false;
    } finally {
      _closeWaiter(nonce);
    }
  }

  Future<void> _handlePresenceRequest(Map<String, Object?> packet, String sourceIp, int sourcePort) async {
    if (!await _verifySignature(packet)) return;
    final target = packet['target_id'];
    final nonce = packet['request_nonce'];
    if (target != identity.publicId || nonce is! String) return;
    final resp = await _buildBase(
      type: 'presence-response',
      extra: {'target_id': identity.publicId, 'request_nonce': nonce, 'subnet': subnet},
      withSeq: true,
    );
    _send(resp, InternetAddress(sourceIp), sourcePort);
  }

  Future<Map<String, Object?>?> lookupPeer(String peerId) async {
    if (trackerAddress == null) return null;
    final parts = trackerAddress!.split(':');
    final host = parts[0];
    final tport = parts.length > 1 ? int.parse(parts[1]) : c.udpTrackerPort;
    final nonce = _uuid.v4();
    final req = await _buildBase(
      type: 'lookup-request',
      extra: {'target_id': peerId, 'request_nonce': nonce},
      withSeq: true,
    );
    _openWaiter(nonce);
    _send(req, InternetAddress(host), tport);
    try {
      final resp = await _nextResponse(nonce, const Duration(seconds: 3));
      if (resp['message_type'] == 'lookup-response' && resp['found'] == true) {
        final encKey = resp['encryption_key'];
        final address = resp['address'];
        if (encKey is String && address is String) {
          await store.upsertPeer(PeerRecord(
            publicId: peerId,
            encryptionKey: encKey,
            lastAddress: address,
            displayName: store.peer(peerId)?.displayName ?? '',
            lastSeenMs: DateTime.now().millisecondsSinceEpoch,
          ));
          return {'publicId': peerId, 'encryptionKey': encKey, 'address': address};
        }
      }
    } catch (_) {
      return null;
    } finally {
      _closeWaiter(nonce);
    }
    return null;
  }

  Future<_ResolvedPeer> _resolvePeer(String peerId) async {
    var peer = await lookupPeer(peerId);
    peer ??= () {
      final cached = store.peer(peerId);
      if (cached == null || cached.lastAddress.isEmpty || cached.encryptionKey == null) return null;
      return {'publicId': peerId, 'encryptionKey': cached.encryptionKey, 'address': cached.lastAddress};
    }();
    if (peer == null) throw const FormatException('peer not found');
    final address = peer['address'] as String?;
    final encKey = peer['encryptionKey'] as String?;
    if (address == null || encKey == null) throw const FormatException('peer address/key missing');
    final ok = await _sendPresence(peerId, address);
    if (!ok) throw const FormatException('peer unavailable');
    return _ResolvedPeer(publicId: peerId, encryptionKey: encKey, address: address);
  }

  // ---------- DM crypto ----------
  List<int> _dmSalt(String a, String b) {
    final sorted = [a, b]..sort();
    return utf8.encode('${sorted[0]}${sorted[1]}');
  }

  List<int> _dmAad(String messageId, String senderId, String targetId, int ts) {
    return utf8.encode('$messageId | $senderId | $targetId | $ts');
  }

  Future<SecretKey> _deriveDmKey(String peerPublicId, String peerEncryptionKeyB64) async {
    final peerX25519 = SimplePublicKey(base64Decode(peerEncryptionKeyB64), type: KeyPairType.x25519);
    final shared = await _x25519.sharedSecretKey(keyPair: identity.encryption, remotePublicKey: peerX25519);
    final sharedBytes = await shared.extractBytes();
    final hkdf = Hkdf(hmac: Hmac.sha256(), outputLength: 32);
    return hkdf.deriveKey(secretKey: SecretKey(sharedBytes), nonce: _dmSalt(identity.publicId, peerPublicId), info: utf8.encode('educhat-dm-v1'));
  }

  Future<Map<String, String>> _encryptForPeer({
    required String peerId,
    required String peerEncryptionKeyB64,
    required String messageId,
    required int timestampMs,
    required String text,
  }) async {
    final key = await _deriveDmKey(peerId, peerEncryptionKeyB64);
    final nonce = _xchacha.newNonce();
    final aad = _dmAad(messageId, identity.publicId, peerId, timestampMs);
    final box = await _xchacha.encrypt(utf8.encode(text), secretKey: key, nonce: nonce, aad: aad);
    final combined = Uint8List.fromList([...box.cipherText, ...box.mac.bytes]);
    return {'nonce': base64Encode(nonce), 'ciphertext': base64Encode(combined)};
  }

  Future<String> _decryptFromPeer(Map<String, Object?> packet) async {
    final senderId = packet['public_id'] as String;
    final senderEnc = packet['encryption_key'] as String;
    final msgId = packet['message_id'] as String;
    final ts = (packet['timestamp_ms'] as num).toInt();
    final targetId = packet['target_id'] as String;
    final nonce = base64Decode(packet['nonce'] as String);
    final cipherCombined = base64Decode(packet['ciphertext'] as String);
    if (cipherCombined.length < 16) throw const FormatException('ciphertext too short');
    final macBytes = cipherCombined.sublist(cipherCombined.length - 16);
    final cipherText = cipherCombined.sublist(0, cipherCombined.length - 16);
    final key = await _deriveDmKey(senderId, senderEnc);
    final aad = _dmAad(msgId, senderId, targetId, ts);
    final clear = await _xchacha.decrypt(
      SecretBox(cipherText, nonce: nonce, mac: Mac(macBytes)),
      secretKey: key,
      aad: aad,
    );
    return utf8.decode(clear);
  }

  // ---------- DM flow ----------
  Future<void> startDm(String peerId, {String intro = 'hi'}) async {
    final peer = await _resolvePeer(peerId);
    final ts = DateTime.now().millisecondsSinceEpoch;
    final msgId = _uuid.v4();
    final enc = await _encryptForPeer(
      peerId: peer.publicId,
      peerEncryptionKeyB64: peer.encryptionKey,
      messageId: msgId,
      timestampMs: ts,
      text: intro,
    );
    final packet = await _buildBase(
      type: 'dm-request',
      extra: {
        'target_id': peer.publicId,
        'encryption_key': base64Encode(identity.encryptionPublicBytes),
        'nonce': enc['nonce'],
        'ciphertext': enc['ciphertext'],
        'display_name': identity.displayName,
        'retry_of': null,
      },
      fixedMessageId: msgId,
      fixedTimestamp: ts,
      withSeq: true,
    );
    await store.upsertConversation(ConversationRecord(
      id: 'dm:${peer.publicId}',
      kind: 'dm',
      peerId: peer.publicId,
      state: 'requested',
      lastMessageAtMs: ts,
      requestId: msgId,
      requestExpiresAtMs: ts + c.dmRequestTimeoutMs,
    ));
    final addr = _parseAddr(peer.address);
    _send(packet, addr.$1, addr.$2);
    _events.add(const NetworkEvent.status('dm request sent'));
    Timer(const Duration(milliseconds: c.dmRequestTimeoutMs), () async {
      final current = store.conversation('dm:${peer.publicId}');
      if (current == null || current.state != 'requested' || current.requestId != msgId) return;
      await store.upsertConversation(ConversationRecord(
        id: current.id,
        kind: 'dm',
        peerId: current.peerId,
        state: 'unavailable',
        lastMessageAtMs: current.lastMessageAtMs,
        requestId: current.requestId,
        requestExpiresAtMs: current.requestExpiresAtMs,
      ));
      _events.add(const NetworkEvent.status('dm request expired'));
    });
  }

  Future<void> sendDmMessage(String peerId, String text) async {
    final conv = store.conversation('dm:$peerId');
    if (conv == null || conv.state != 'active') {
      await startDm(peerId, intro: text);
      return;
    }
    final peer = await _resolvePeer(peerId);
    final textBytes = utf8.encode(text);
    if (textBytes.isEmpty || textBytes.length > c.dmTextMax) {
      throw const FormatException('DM must be 1-384 UTF-8 bytes');
    }
    final ts = DateTime.now().millisecondsSinceEpoch;
    final msgId = _uuid.v4();
    final enc = await _encryptForPeer(
      peerId: peer.publicId,
      peerEncryptionKeyB64: peer.encryptionKey,
      messageId: msgId,
      timestampMs: ts,
      text: text,
    );
    final packet = await _buildBase(
      type: 'dm-message',
      extra: {
        'target_id': peer.publicId,
        'encryption_key': base64Encode(identity.encryptionPublicBytes),
        'nonce': enc['nonce'],
        'ciphertext': enc['ciphertext'],
        'display_name': identity.displayName,
      },
      fixedMessageId: msgId,
      fixedTimestamp: ts,
      withSeq: true,
    );
    final msg = ChatMessage(
      id: msgId,
      conversationId: 'dm:$peerId',
      senderId: identity.publicId,
      senderName: identity.displayName,
      content: text,
      timestampMs: ts,
      senderSeq: (packet['seq'] as num).toInt(),
      isOutgoing: true,
      state: 'sent',
      kind: 'text',
    );
    await store.addMessage(msg);
    _events.add(NetworkEvent.message(msg));
    final addr = _parseAddr(peer.address);
    _send(packet, addr.$1, addr.$2);
    // ack timeout
    Future.delayed(const Duration(milliseconds: c.dmAckTimeoutMs), () async {
      final m = store.messages('dm:$peerId').where((m) => m.id == msgId).toList();
      if (m.isNotEmpty && m.last.state == 'sent') {
        await store.updateMessageState(msgId, 'failed');
        _events.add(const NetworkEvent.status('dm ack timeout'));
      }
    });
  }

  Future<void> _handleDmRequest(Map<String, Object?> packet, String sourceIp, int sourcePort) async {
    if (!await _verifySignature(packet)) return;
    if (packet['target_id'] != identity.publicId) return;
    final senderId = packet['public_id'];
    final senderEnc = packet['encryption_key'];
    final msgId = packet['message_id'];
    if (senderId is! String || senderEnc is! String || msgId is! String) return;
    if (store.hasSeen(msgId)) return;
    await store.markSeen(msgId);
    final senderName = (packet['display_name'] as String?) ?? senderId.substring(0, 12);
    await store.upsertPeer(PeerRecord(
      publicId: senderId,
      encryptionKey: senderEnc,
      displayName: senderName,
      lastAddress: '$sourceIp:$sourcePort',
      lastSeenMs: DateTime.now().millisecondsSinceEpoch,
    ));
    String text;
    try {
      text = await _decryptFromPeer(packet);
    } catch (_) {
      return;
    }
    // auto-accept for minimal online-only flow
    await store.upsertConversation(ConversationRecord(
      id: 'dm:$senderId',
      kind: 'dm',
      peerId: senderId,
      state: 'active',
      lastMessageAtMs: DateTime.now().millisecondsSinceEpoch,
    ));
    final msg = ChatMessage(
      id: msgId,
      conversationId: 'dm:$senderId',
      senderId: senderId,
      senderName: senderName,
      content: text,
      timestampMs: (packet['timestamp_ms'] as num?)?.toInt() ?? DateTime.now().millisecondsSinceEpoch,
      senderSeq: (packet['seq'] as num?)?.toInt() ?? 0,
      isOutgoing: false,
      state: 'delivered',
      kind: 'text',
    );
    if (await store.addMessage(msg)) _events.add(NetworkEvent.message(msg));
    await _sendDmResponse(requestPacket: packet, accepted: true, reason: '');
  }

  Future<void> _sendDmResponse({required Map<String, Object?> requestPacket, required bool accepted, required String reason}) async {
    final peerId = requestPacket['public_id'] as String;
    final peer = store.peer(peerId);
    if (peer?.encryptionKey == null) return;
    final ts = DateTime.now().millisecondsSinceEpoch;
    final msgId = _uuid.v4();
    final enc = await _encryptForPeer(
      peerId: peerId,
      peerEncryptionKeyB64: peer!.encryptionKey!,
      messageId: msgId,
      timestampMs: ts,
      text: reason,
    );
    final packet = await _buildBase(
      type: 'dm-response',
      extra: {
        'target_id': peerId,
        'encryption_key': base64Encode(identity.encryptionPublicBytes),
        'nonce': enc['nonce'],
        'ciphertext': enc['ciphertext'],
        'display_name': identity.displayName,
        'request_message_id': requestPacket['message_id'],
        'accepted': accepted,
      },
      fixedMessageId: msgId,
      fixedTimestamp: ts,
      withSeq: true,
    );
    final addr = peer.lastAddress.isNotEmpty ? _parseAddr(peer.lastAddress) : null;
    if (addr != null) _send(packet, addr.$1, addr.$2);
  }

  Future<void> _handleDmResponse(Map<String, Object?> packet, String sourceIp, int sourcePort) async {
    if (!await _verifySignature(packet)) return;
    if (packet['target_id'] != identity.publicId) return;
    final senderId = packet['public_id'];
    if (senderId is! String) return;
    final msgId = packet['message_id'];
    if (msgId is String) {
      if (store.hasSeen(msgId)) return;
      await store.markSeen(msgId);
    }
    final accepted = packet['accepted'] == true;
    final convId = 'dm:$senderId';
    final existing = store.conversation(convId);
    if (existing == null ||
        existing.state != 'requested' ||
        existing.requestId != packet['request_message_id']) {
      return;
    }
    await store.upsertConversation(ConversationRecord(
      id: convId,
      kind: 'dm',
      peerId: senderId,
      state: accepted ? 'active' : 'declined',
      lastMessageAtMs: DateTime.now().millisecondsSinceEpoch,
    ));
    _events.add(NetworkEvent.status(accepted ? 'dm accepted' : 'dm declined'));
  }

  Future<void> _handleDmMessage(Map<String, Object?> packet, String sourceIp, int sourcePort) async {
    if (!await _verifySignature(packet)) return;
    if (packet['target_id'] != identity.publicId) return;
    final senderId = packet['public_id'];
    final msgId = packet['message_id'];
    if (senderId is! String || msgId is! String) return;
    if (store.hasSeen(msgId)) return;
    await store.markSeen(msgId);
    final conv = store.conversation('dm:$senderId');
    if (conv == null || conv.state != 'active') return;
    String text;
    try {
      text = await _decryptFromPeer(packet);
    } catch (_) {
      return;
    }
    final msg = ChatMessage(
      id: msgId,
      conversationId: 'dm:$senderId',
      senderId: senderId,
      senderName: (packet['display_name'] as String?) ?? senderId.substring(0, 12),
      content: text,
      timestampMs: (packet['timestamp_ms'] as num?)?.toInt() ?? DateTime.now().millisecondsSinceEpoch,
      senderSeq: (packet['seq'] as num?)?.toInt() ?? 0,
      isOutgoing: false,
      state: 'delivered',
      kind: 'text',
    );
    if (await store.addMessage(msg)) _events.add(NetworkEvent.message(msg));
    // send ack
    final ack = await _buildBase(
      type: 'dm-ack',
      extra: {'target_id': senderId, 'ack_message_id': msgId},
      withSeq: true,
    );
    _send(ack, InternetAddress(sourceIp), sourcePort);
  }

  Future<void> _handleDmAck(Map<String, Object?> packet) async {
    if (!await _verifySignature(packet)) return;
    if (packet['target_id'] != identity.publicId) return;
    final ackId = packet['ack_message_id'];
    if (ackId is! String) return;
    await store.updateMessageState(ackId, 'delivered');
    _events.add(const NetworkEvent.status('dm delivered'));
  }

  // ---------- file transfer (minimal online-only) ----------
  Future<void> sendFileOffer(String peerId, String path) async {
    final peer = await _resolvePeer(peerId);
    final file = File(path);
    if (!await file.exists()) throw const FormatException('file not found');
    final bytes = await file.readAsBytes();
    if (bytes.length > c.fileMaxBytes) throw const FormatException('file too large (max 200 MB)');
    final sha = await Sha256().hash(bytes);
    final shaHex = sha.bytes.map((b) => b.toRadixString(16).padLeft(2, '0')).join();
    final ts = DateTime.now().millisecondsSinceEpoch;
    final msgId = _uuid.v4();
    final fileId = _uuid.v4();
    final name = path.split(Platform.pathSeparator).last;
    final offer = {
      'file_id': fileId,
      'peer_id': peerId,
      'direction': 'out',
      'name': name,
      'size': bytes.length,
      'mime': 'application/octet-stream',
      'sha256': shaHex,
      'path': path,
      'state': 'offered',
      'address': peer.address,
      'expires_at_ms': ts + c.fileOfferTtlMs,
    };
    _fileOffers[fileId] = offer;
    final packet = await _buildBase(
      type: 'file-offer',
      extra: {
        'target_id': peerId,
        'file_id': fileId,
        'name': name,
        'size': bytes.length,
        'mime': 'application/octet-stream',
        'sha256': shaHex,
        'expires_at_ms': ts + c.fileOfferTtlMs,
      },
      fixedMessageId: msgId,
      fixedTimestamp: ts,
      withSeq: true,
    );
    final addr = _parseAddr(peer.address);
    _send(packet, addr.$1, addr.$2);
    await store.addMessage(ChatMessage(
      id: 'file:$fileId',
      conversationId: 'dm:$peerId',
      senderId: identity.publicId,
      senderName: identity.displayName,
      content: '[file offered] $name (${bytes.length} bytes)',
      timestampMs: ts,
      senderSeq: (packet['seq'] as num).toInt(),
      isOutgoing: true,
      state: 'offered',
      kind: 'file',
    ));
    _events.add(const NetworkEvent.status('file offer sent'));
  }

  Future<void> _handleFileOffer(Map<String, Object?> packet, String sourceIp, int sourcePort) async {
    if (!await _verifySignature(packet)) return;
    if (packet['target_id'] != identity.publicId) return;
    final senderId = packet['public_id'];
    final fileId = packet['file_id'];
    if (senderId is! String || fileId is! String) return;
    final msgId = packet['message_id'];
    if (msgId is String) {
      if (store.hasSeen(msgId)) return;
      await store.markSeen(msgId);
    }
    final name = (packet['name'] as String?) ?? 'file';
    final size = (packet['size'] as num?)?.toInt() ?? 0;
    if (size <= 0 || size > c.fileMaxBytes) return;
    if (utf8.encode(name).length > 255) return;
    final sha = (packet['sha256'] as String?) ?? '';
    final mime = (packet['mime'] as String?) ?? 'application/octet-stream';
    final expires = (packet['expires_at_ms'] as num?)?.toInt() ?? 0;
    // ensure DM conversation exists/active for minimal flow
    final conv = store.conversation('dm:$senderId');
    if (conv == null || conv.state != 'active') {
      // auto-activate if we had contact
      await store.upsertConversation(ConversationRecord(
        id: 'dm:$senderId', kind: 'dm', peerId: senderId, state: 'active', lastMessageAtMs: DateTime.now().millisecondsSinceEpoch));
    }
    final dir = await getApplicationSupportDirectory();
    final recvDir = Directory(pJoin(dir.path, 'downloads'));
    await recvDir.create(recursive: true);
    final safeName = name.replaceAll(r'\', '/').split('/').last;
    final savePath = pJoin(recvDir.path, '${fileId}_$safeName');
    _fileOffers[fileId] = {
      'file_id': fileId,
      'peer_id': senderId,
      'direction': 'in',
      'name': name,
      'size': size,
      'mime': mime,
      'sha256': sha,
      'path': savePath,
      'state': 'offered',
      'address': '$sourceIp:$sourcePort',
      'expires_at_ms': expires,
    };
    await store.addMessage(ChatMessage(
      id: 'file:$fileId',
      conversationId: 'dm:$senderId',
      senderId: senderId,
      senderName: (packet['display_name'] as String?) ?? senderId.substring(0, 12),
      content: '[file offer] $name ($size bytes) - auto-accepting',
      timestampMs: (packet['timestamp_ms'] as num?)?.toInt() ?? DateTime.now().millisecondsSinceEpoch,
      senderSeq: (packet['seq'] as num?)?.toInt() ?? 0,
      isOutgoing: false,
      state: 'offered',
      kind: 'file',
    ));
    _events.add(NetworkEvent.data('file_offer', {'file_id': fileId, 'name': name, 'from': senderId}));
    // auto-accept
    await _acceptFileOffer(fileId);
  }

  Future<void> _acceptFileOffer(String fileId) async {
    final offer = _fileOffers[fileId];
    if (offer == null || offer['direction'] != 'in') return;
    final peerId = offer['peer_id'] as String;
    final addrStr = offer['address'] as String;
    final addr = _parseAddr(addrStr);
    final packet = await _buildBase(
      type: 'file-accept',
      extra: {'target_id': peerId, 'file_id': fileId, 'tcp_port': tcpPort},
      withSeq: true,
    );
    _send(packet, addr.$1, addr.$2);
    offer['state'] = 'accepted';
  }

  Future<void> _handleFileAccept(Map<String, Object?> packet, String sourceIp, int sourcePort) async {
    if (!await _verifySignature(packet)) return;
    if (packet['target_id'] != identity.publicId) return;
    final fileId = packet['file_id'];
    if (fileId is! String) return;
    final offer = _fileOffers[fileId];
    if (offer == null || offer['direction'] != 'out' || offer['state'] != 'offered') return;
    if (packet['public_id'] != offer['peer_id']) return;
    final peerTcpPort = (packet['tcp_port'] as num?)?.toInt() ?? c.tcpBulkPort;
    offer['state'] = 'accepted';
    // send file over TCP
    unawaited(_sendFileTransfer(offer, sourceIp, peerTcpPort));
  }

  Future<void> _handleFileDecline(Map<String, Object?> packet) async {
    if (!await _verifySignature(packet)) return;
    final fileId = packet['file_id'];
    if (fileId is! String) return;
    final offer = _fileOffers[fileId];
    if (offer != null) offer['state'] = 'declined';
    _events.add(const NetworkEvent.status('file declined'));
  }

  Future<void> _sendFileTransfer(Map<String, Object?> offer, String host, int portNum) async {
    try {
      final path = offer['path'] as String;
      final bytes = await File(path).readAsBytes();
      final header = await _buildBase(
        type: 'file-transfer',
        extra: {
          'target_id': offer['peer_id'],
          'file_id': offer['file_id'],
          'name': offer['name'],
          'size': bytes.length,
          'mime': offer['mime'],
          'sha256': offer['sha256'],
          'payload_size': bytes.length,
        },
        withSeq: true,
      );
      final socket = await Socket.connect(host, portNum, timeout: const Duration(seconds: 10));
      try {
        _writeFrame(socket, header);
        socket.add(bytes);
        await socket.flush();
      } finally {
        await socket.close();
      }
      offer['state'] = 'sent';
      await store.updateMessageState('file:${offer['file_id']}', 'sent');
      _events.add(const NetworkEvent.status('file sent'));
    } catch (e) {
      offer['state'] = 'failed';
      await store.updateMessageState('file:${offer['file_id']}', 'failed');
      _events.add(NetworkEvent.status('file send failed: $e'));
    }
  }

  // ---------- TCP ----------
  void _handleTcpClient(Socket socket) {
    socket.timeout(const Duration(milliseconds: c.tcpIdleTimeoutMs));
    final builder = BytesBuilder(copy: false);
    socket.listen((data) async {
      builder.add(data);
      final buf = builder.takeBytes();
      try {
        final frame = _tryReadFrame(buf);
        if (frame == null) {
          // not enough data yet; put back
          builder.add(buf);
          return;
        }
        builder.add(frame.remaining);
        await _handleTcpFrame(socket, frame.header, frame.payload);
      } catch (_) {
        try { await socket.close(); } catch (_) {}
      }
    }, onError: (_) async {
      try { await socket.close(); } catch (_) {}
    }, onDone: () async {
      try { await socket.close(); } catch (_) {}
    });
  }

  _Frame? _tryReadFrame(Uint8List buf) {
    if (buf.length < 4) return null;
    final len = ByteData.sublistView(buf, 0, 4).getUint32(0, Endian.big);
    if (len > c.tcpHeaderMax) throw const FormatException('tcp header too large');
    if (buf.length < 4 + len) return null;
    final headerBytes = buf.sublist(4, 4 + len);
    final headerDecoded = CanonicalJson.decodeBytes(headerBytes);
    if (headerDecoded is! Map<String, Object?>) throw const FormatException('bad tcp header');
    final payloadSize = (headerDecoded['payload_size'] as num?)?.toInt() ?? 0;
    final total = 4 + len + payloadSize;
    if (buf.length < total) return null;
    final payload = buf.sublist(4 + len, total);
    final remaining = Uint8List.fromList(buf.sublist(total));
    return _Frame(headerDecoded, payload, remaining);
  }

  void _writeFrame(Socket socket, Map<String, Object?> header) {
    final bytes = CanonicalJson.encodeBytes(header);
    final lenBuf = ByteData(4)..setUint32(0, bytes.length, Endian.big);
    socket.add(lenBuf.buffer.asUint8List());
    socket.add(bytes);
  }

  Future<void> _handleTcpFrame(Socket socket, Map<String, Object?> header, Uint8List payload) async {
    if (!await _verifySignature(header)) return;
    if (!_acceptSeq(header)) return;
    final type = header['message_type'];
    if (type != 'file-transfer') return;
    if (header['target_id'] != identity.publicId) return;
    final fileId = header['file_id'];
    if (fileId is! String) return;
    final offer = _fileOffers[fileId];
    if (offer == null || offer['direction'] != 'in' || offer['state'] != 'accepted') return;
    if (header['public_id'] != offer['peer_id']) return;
    if (header['sha256'] != offer['sha256'] || header['size'] != offer['size']) return;
    final payloadSize = (header['payload_size'] as num?)?.toInt() ?? -1;
    if (payloadSize != offer['size'] || payload.length != payloadSize) return;
    // verify sha256
    final sha = await Sha256().hash(payload);
    final shaHex = sha.bytes.map((b) => b.toRadixString(16).padLeft(2, '0')).join();
    if (shaHex != offer['sha256']) return;
    final savePath = offer['path'] as String;
    final tmp = File('$savePath.part');
    await tmp.writeAsBytes(payload, flush: true);
    await tmp.rename(savePath);
    offer['state'] = 'received';
    final peerId = offer['peer_id'] as String;
    await store.addMessage(ChatMessage(
      id: 'file-recv:$fileId',
      conversationId: 'dm:$peerId',
      senderId: peerId,
      senderName: store.peer(peerId)?.displayName ?? peerId.substring(0, 12),
      content: '[file received] ${offer['name']} -> $savePath',
      timestampMs: DateTime.now().millisecondsSinceEpoch,
      senderSeq: 0,
      isOutgoing: false,
      state: 'received',
      kind: 'file',
    ));
    _events.add(NetworkEvent.data('file_received', {'file_id': fileId, 'path': savePath}));
    try { await socket.close(); } catch (_) {}
  }

  // ---------- helpers ----------
  Future<Map<String, Object?>> _buildBase({
    required String type,
    required Map<String, Object?> extra,
    required bool withSeq,
    int? fixedSeq,
    int? fixedTimestamp,
    String? fixedMessageId,
  }) async {
    final seq = fixedSeq ?? (withSeq ? await identityService.nextSeq(identity) : identity.seq);
    final packet = <String, Object?>{
      'application': c.application,
      'version': c.wireVersion,
      'message_type': type,
      'message_id': fixedMessageId ?? _uuid.v4(),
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
      if (packet['application'] != c.application || packet['version'] != c.wireVersion) return false;
      final timestamp = packet['timestamp_ms'];
      final sequence = packet['seq'];
      if (timestamp is! int || timestamp < 0 || sequence is! int || sequence < 1 || sequence > 0xFFFFFFFF) {
        return false;
      }
      final unsigned = Map<String, Object?>.from(packet)..remove('signature');
      final bytes = CanonicalJson.encodeBytes(unsigned);
      final publicKey = SimplePublicKey(base64Decode(pk), type: KeyPairType.ed25519);
      return await _ed25519.verify(bytes, signature: Signature(base64Decode(sig), publicKey: publicKey));
    } catch (_) {
      return false;
    }
  }

  Future<bool> _verifySignatureWithPublicKey(Map<String, Object?> packet, String publicKeyB64) async {
    try {
      final sig = packet['signature'];
      if (sig is! String || packet['public_id'] != publicKeyB64) return false;
      final unsigned = Map<String, Object?>.from(packet)..remove('signature');
      final bytes = CanonicalJson.encodeBytes(unsigned);
      final publicKey = SimplePublicKey(base64Decode(publicKeyB64), type: KeyPairType.ed25519);
      return await _ed25519.verify(bytes, signature: Signature(base64Decode(sig), publicKey: publicKey));
    } catch (_) {
      return false;
    }
  }

  void _send(Map<String, Object?> packet, InternetAddress address, int destPort) {
    final bytes = CanonicalJson.encodeBytes(packet);
    if (bytes.length > c.maxUdpDatagram) {
      throw const FormatException('packet exceeds UDP limit');
    }
    _udp?.send(bytes, address, destPort);
  }

  (InternetAddress, int) _parseAddr(String addr) {
    final parts = addr.split(':');
    final host = parts[0];
    final p = parts.length > 1 ? int.parse(parts[1]) : c.udpChatPort;
    return (InternetAddress(host), p);
  }
}

class _Iface {
  final String localIp;
  final String subnet;
  final int prefix;
  final String broadcast;
  _Iface({required this.localIp, required this.subnet, required this.prefix, required this.broadcast});
}

class _ResolvedPeer {
  final String publicId;
  final String encryptionKey;
  final String address;
  _ResolvedPeer({required this.publicId, required this.encryptionKey, required this.address});
}

class _Frame {
  final Map<String, Object?> header;
  final Uint8List payload;
  final Uint8List remaining;
  _Frame(this.header, this.payload, this.remaining);
}

String pJoin(String a, String b) {
  if (a.endsWith(Platform.pathSeparator)) return '$a$b';
  return '$a${Platform.pathSeparator}$b';
}
