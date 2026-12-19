class ChatMessage {
  final String id;
  final String conversationId;
  final String senderId;
  final String senderName;
  final String content;
  final int timestampMs;
  final int senderSeq;
  final bool isOutgoing;
  final String state;
  final String kind; // text | file

  const ChatMessage({
    required this.id,
    required this.conversationId,
    required this.senderId,
    required this.senderName,
    required this.content,
    required this.timestampMs,
    required this.senderSeq,
    required this.isOutgoing,
    required this.state,
    this.kind = 'text',
  });

  Map<String, Object?> toJson() => {
        'id': id,
        'conversationId': conversationId,
        'senderId': senderId,
        'senderName': senderName,
        'content': content,
        'timestampMs': timestampMs,
        'senderSeq': senderSeq,
        'isOutgoing': isOutgoing,
        'state': state,
        'kind': kind,
      };

  static ChatMessage fromJson(Map<String, Object?> json) => ChatMessage(
        id: (json['id'] as String?) ?? '',
        conversationId: (json['conversationId'] as String?) ?? (json['channel'] as String?) ?? 'vlan',
        senderId: (json['senderId'] as String?) ?? '',
        senderName: (json['senderName'] as String?) ?? 'Unknown',
        content: (json['content'] as String?) ?? '',
        timestampMs: (json['timestampMs'] as num?)?.toInt() ?? 0,
        senderSeq: (json['senderSeq'] as num?)?.toInt() ?? 0,
        isOutgoing: json['isOutgoing'] as bool? ?? false,
        state: (json['state'] as String?) ?? 'sent',
        kind: (json['kind'] as String?) ?? 'text',
      );
}
