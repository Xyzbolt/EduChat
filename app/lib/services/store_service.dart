import 'dart:convert';
import 'dart:io';

import 'package:path/path.dart' as p;
import 'package:path_provider/path_provider.dart';

import '../models/message.dart';
import 'constants.dart' as c;

class StoreService {
  Map<String, Object?> _data = {
    'messages': <Object?>[],
    'seen': <Object?>[],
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
        _data = decoded;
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

  List<ChatMessage> messages(String channel) {
    final raw = (_data['messages'] as List?) ?? const [];
    final out = <ChatMessage>[];
    for (final item in raw) {
      if (item is Map) {
        final msg = ChatMessage.fromJson(item.cast<String, Object?>());
        if (msg.channel == channel) out.add(msg);
      }
    }
    return out;
  }

  Future<bool> addMessage(ChatMessage message) async {
    final raw = ((_data['messages'] as List?) ?? []).cast<Object?>().toList();
    for (final item in raw) {
      if (item is Map && item['id'] == message.id) return false;
    }
    raw.add(message.toJson());
    // keep last N per channel
    final kept = <Object?>[];
    final counts = <String, int>{};
    for (final item in raw.reversed) {
      if (item is! Map) continue;
      final channel = item['channel'] as String? ?? '';
      final count = counts[channel] ?? 0;
      if (count >= c.historyLimit) continue;
      counts[channel] = count + 1;
      kept.add(item);
    }
    kept.sort((a, b) {
      final am = a as Map;
      final bm = b as Map;
      return ((am['timestampMs'] as num?) ?? 0).compareTo((bm['timestampMs'] as num?) ?? 0);
    });
    _data['messages'] = kept;
    await _save();
    return true;
  }
}
