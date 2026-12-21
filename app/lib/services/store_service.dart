import 'dart:convert';
import 'dart:io';

import 'package:path/path.dart' as p;
import 'package:path_provider/path_provider.dart';

import '../models/message.dart';
import 'constants.dart' as c;

class PeerRecord {
  final String publicId;
  final String? encryptionKey;
  final String displayName;
  final String lastAddress;
  final int lastSeenMs;

  const PeerRecord({
    required this.publicId,
    this.encryptionKey,
    this.displayName = '',
    this.lastAddress = '',
    this.lastSeenMs = 0,
  });

  Map<String, Object?> toJson() => {
        'publicId': publicId,
        'encryptionKey': encryptionKey,
        'displayName': displayName,
        'lastAddress': lastAddress,
        'lastSeenMs': lastSeenMs,
      };

  static PeerRecord fromJson(Map<String, Object?> json) => PeerRecord(
        publicId: (json['publicId'] as String?) ?? '',
        encryptionKey: json['encryptionKey'] as String?,
        displayName: (json['displayName'] as String?) ?? '',
        lastAddress: (json['lastAddress'] as String?) ?? '',
        lastSeenMs: (json['lastSeenMs'] as num?)?.toInt() ?? 0,
      );
}

class ConversationRecord {
  final String id;
  final String kind; // channel | dm
  final String peerId;
  final String state; // active | requested | incoming | unavailable | declined
  final int lastMessageAtMs;
  final String? requestId;
  final int? requestExpiresAtMs;

  const ConversationRecord({
    required this.id,
    required this.kind,
    this.peerId = '',
    this.state = 'active',
    this.lastMessageAtMs = 0,
    this.requestId,
    this.requestExpiresAtMs,
  });

  Map<String, Object?> toJson() => {
        'id': id,
        'kind': kind,
        'peerId': peerId,
        'state': state,
        'lastMessageAtMs': lastMessageAtMs,
        'requestId': requestId,
        'requestExpiresAtMs': requestExpiresAtMs,
      };

  static ConversationRecord fromJson(Map<String, Object?> json) => ConversationRecord(
        id: (json['id'] as String?) ?? '',
        kind: (json['kind'] as String?) ?? 'channel',
        peerId: (json['peerId'] as String?) ?? '',
        state: (json['state'] as String?) ?? 'active',
        lastMessageAtMs: (json['lastMessageAtMs'] as num?)?.toInt() ?? 0,
        requestId: json['requestId'] as String?,
        requestExpiresAtMs: (json['requestExpiresAtMs'] as num?)?.toInt(),
      );
}

class StoreService {
  Map<String, Object?> _data = {
    'messages': <Object?>[],
    'seen': <Object?>[],
    'peers': <Object, Object?>{},
    'conversations': <Object, Object?>{},
    'tracker': <String, Object?>{},
  };

  Future<File> _file() async {
    final dir = await getApplicationSupportDirectory();
    await dir.create(recursive: true);
    return File(p.join(dir.path, 'state.json'));
  }

  Future<void> load() async {
    final file = await _file();
    if (!await file.exists()) return;
    try {
      final decoded = jsonDecode(await file.readAsString());
      if (decoded is Map<String, Object?>) {
        _data = {
          'messages': decoded['messages'] is List ? decoded['messages'] : <Object?>[],
          'seen': decoded['seen'] is List ? decoded['seen'] : <Object?>[],
          'peers': decoded['peers'] is Map ? decoded['peers'] : <Object, Object?>{},
          'conversations': decoded['conversations'] is Map ? decoded['conversations'] : <Object, Object?>{},
          'tracker': decoded['tracker'] is Map ? decoded['tracker'] : <String, Object?>{},
        };
      }
    } catch (_) {
      // keep empty state
    }
  }

  Future<void> _save() async {
    final file = await _file();
    final tmp = File('${file.path}.tmp');
    await tmp.writeAsString(const JsonEncoder.withIndent('  ').convert(_data), flush: true);
    await tmp.rename(file.path);
  }

  ({String? address, String key}) trackerConfig() {
    final raw = _data['tracker'];
    if (raw is! Map<String, Object?>) return (address: null, key: '');
    return (
      address: raw['address'] as String?,
      key: (raw['key'] as String?) ?? '',
    );
  }

  Future<void> setTrackerConfig(String? address, String key) async {
    _data['tracker'] = <String, Object?>{'address': address, 'key': key};
    await _save();
  }

  List<ChatMessage> messages(String conversationId) {
    final raw = (_data['messages'] as List?) ?? const [];
    final out = <ChatMessage>[];
    for (final item in raw) {
      if (item is Map) {
        final msg = ChatMessage.fromJson(item.cast<String, Object?>());
        if (msg.conversationId == conversationId) out.add(msg);
      }
    }
    return out;
  }

  List<ConversationRecord> conversations() {
    final raw = (_data['conversations'] as Map?) ?? const {};
    final out = <ConversationRecord>[];
    for (final entry in raw.entries) {
      final value = entry.value;
      if (value is Map) {
        out.add(ConversationRecord.fromJson(value.cast<String, Object?>()));
      }
    }
    out.sort((a, b) => b.lastMessageAtMs.compareTo(a.lastMessageAtMs));
    return out;
  }

  ConversationRecord? conversation(String id) {
    final raw = (_data['conversations'] as Map?) ?? const {};
    final value = raw[id];
    if (value is Map) return ConversationRecord.fromJson(value.cast<String, Object?>());
    return null;
  }

  Future<void> upsertConversation(ConversationRecord record) async {
    final raw = Map<String, Object?>.from((_data['conversations'] as Map?)?.cast<String, Object?>() ?? const {});
    raw[record.id] = record.toJson();
    _data['conversations'] = raw;
    await _save();
  }

  PeerRecord? peer(String publicId) {
    final raw = (_data['peers'] as Map?) ?? const {};
    final value = raw[publicId];
    if (value is Map) return PeerRecord.fromJson(value.cast<String, Object?>());
    return null;
  }

  Future<void> upsertPeer(PeerRecord record) async {
    final raw = Map<String, Object?>.from((_data['peers'] as Map?)?.cast<String, Object?>() ?? const {});
    raw[record.publicId] = record.toJson();
    _data['peers'] = raw;
    await _save();
  }

  bool hasSeen(String messageId) {
    final raw = ((_data['seen'] as List?) ?? const []).cast<Object?>();
    return raw.contains(messageId);
  }

  Future<void> markSeen(String messageId) async {
    final raw = ((_data['seen'] as List?) ?? []).cast<Object?>().toList();
    if (raw.contains(messageId)) return;
    raw.add(messageId);
    if (raw.length > c.seenWindow) {
      raw.removeRange(0, raw.length - c.seenWindow);
    }
    _data['seen'] = raw;
    await _save();
  }

  Future<bool> addMessage(ChatMessage message) async {
    final raw = ((_data['messages'] as List?) ?? []).cast<Object?>().toList();
    for (final item in raw) {
      if (item is Map && item['id'] == message.id) return false;
    }
    raw.add(message.toJson());
    final kept = <Object?>[];
    final counts = <String, int>{};
    for (final item in raw.reversed) {
      if (item is! Map) continue;
      final conv = item['conversationId'] as String? ?? item['channel'] as String? ?? '';
      final count = counts[conv] ?? 0;
      if (count >= c.historyLimit) continue;
      counts[conv] = count + 1;
      kept.add(item);
    }
    kept.sort((a, b) {
      final am = a as Map;
      final bm = b as Map;
      return ((am['timestampMs'] as num?) ?? 0).compareTo((bm['timestampMs'] as num?) ?? 0);
    });
    _data['messages'] = kept;
    // update conversation timestamp
    final convRaw = Map<String, Object?>.from((_data['conversations'] as Map?)?.cast<String, Object?>() ?? const {});
    final existing = convRaw[message.conversationId];
    final prev = existing is Map ? existing.cast<String, Object?>() : <String, Object?>{};
    convRaw[message.conversationId] = {
      'id': message.conversationId,
      'kind': message.conversationId.startsWith('dm:') ? 'dm' : 'channel',
      'peerId': prev['peerId'] ?? (message.conversationId.startsWith('dm:') ? message.conversationId.substring(3) : ''),
      'state': prev['state'] ?? 'active',
      'lastMessageAtMs': message.timestampMs,
      'requestId': prev['requestId'],
      'requestExpiresAtMs': prev['requestExpiresAtMs'],
    };
    _data['conversations'] = convRaw;
    await _save();
    return true;
  }

  Future<void> updateMessageState(String messageId, String state) async {
    final raw = ((_data['messages'] as List?) ?? []).cast<Object?>().toList();
    var changed = false;
    for (var i = 0; i < raw.length; i++) {
      final item = raw[i];
      if (item is Map && item['id'] == messageId) {
        final m = Map<String, Object?>.from(item.cast<String, Object?>());
        m['state'] = state;
        raw[i] = m;
        changed = true;
      }
    }
    if (changed) {
      _data['messages'] = raw;
      await _save();
    }
  }
}
