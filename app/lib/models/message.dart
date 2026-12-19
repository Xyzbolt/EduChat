class ChatMessage {
  final String id;
  final String channel;
  final String senderId;
  final String senderName;
  final String content;
  final int timestampMs;
  final int senderSeq;
  final bool isOutgoing;
  final String state;

  const ChatMessage({
    required this.id,
    required this.channel,
    required this.senderId,
    required this.senderName,
    required this.content,
    required this.timestampMs,
    required this.senderSeq,
    required this.isOutgoing,
    required this.state,
  });

  Map<String, Object?> toJson() => {
        'id': id,
        'channel': channel,
        'senderId': senderId,
        'senderName': senderName,
        'content': content,
        'timestampMs': timestampMs,
        'senderSeq': senderSeq,
        'isOutgoing': isOutgoing,
        'state': state,
      };

  static ChatMessage fromJson(Map<String, Object?> json) => ChatMessage(
        id: json['id'] as String,
        channel: json['channel'] as String,
        senderId: json['senderId'] as String,
        senderName: json['senderName'] as String,
        content: json['content'] as String,
        timestampMs: json['timestampMs'] as int,
        senderSeq: (json['senderSeq'] as num?)?.toInt() ?? 0,
        isOutgoing: json['isOutgoing'] as bool? ?? false,
        state: json['state'] as String? ?? 'sent',
      );
}
