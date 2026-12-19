
# Outline
---
1. Roles
   1. Node
   2. SuperNode
2. Security
3. Local Storage
4. Connection Lifecycle
5. Group Chats
6. DMs
7. Files
8. Android Constraints
9. Open Questions


# Roles
---

## Node:

1. Send and Receive messages:
   1. Group Chats: the local `vlan` channel and the university-wide `university` channel.
   2. DMs: direct peer-to-peer messages, encrypted end-to-end.
2. Send and Receive files:
   1. DMs: the receiver must accept the file for transmission to start.
3. Save pseudo-ephemeral chat:
   The last 200 messages per conversation are saved, with older messages being deleted.
4. Register with the tracker:
   On startup, on resume, on an IP or subnet change, after discovering a new tracker, when `tracker_boot_id` changes, and after a tracker request fails. There is no periodic ping.
5. Recover missing messages:
   Compare the local history with the supernode's inventory and request what is missing.

## SuperNode:

1. Connect VLANs:
   Relay `university` channel messages between subnets using the supernode map from the tracker.
2. Keep subnet history:
   Store the last 200 group messages per channel seen on its subnet.
3. Serve history:
   Send stored messages to a connecting node, or to a node that reports missing messages, over TCP.
4. Stay healthy:
   Keep all normal node duties and answer `supernode-probe` from the tracker. A supernode does not ping.
5. Acknowledge relay:
   Send `relay-ack` for every `university` message accepted from the subnet or from a peer supernode.

# Security
---

1. Keys
   1. Each install generates two keypairs at sign-up:
      1. Ed25519 for signing and identity.
      2. X25519 for DM encryption.
   2. The public Ed25519 key is the public ID. The public X25519 key is registered as the encryption key.
   3. Private keys never leave the device and are encrypted at rest with a key held by Android Keystore.
2. Signatures
   1. Every JSON packet is signed by its sender using the canonical JSON rules in packets.md.
   2. Verify the signature before parsing fields that affect state.
   3. The tracker signs its responses with its own pinned key. The app embeds the tracker public key at build time.
   4. A tracker address learned from `TRACKER_IS` is only a hint. It becomes trusted only after a signed `connection-challenge` verifies.
3. Group messages
   1. Signed, but not encrypted. Anyone on the subnet can read them.
   2. `display_name` is carried in each message so a receiver can render the sender without a lookup.
4. DMs
   1. Content is encrypted with X25519 + HKDF-SHA256 + XChaCha20-Poly1305.
   2. Shared secret: X25519(my private key, peer public key), expanded with HKDF-SHA256 using info `educhat-dm-v1` and salt equal to the UTF-8 bytes of the two base64 public IDs sorted lexicographically and concatenated. The output is a 32-byte key.
   3. Each message uses a random 24-byte nonce. The cipher is XChaCha20-Poly1305, not the 12-byte-nonce IETF variant.
   4. Associated data is `message_id | public_id | target_id | timestamp_ms`, with `public_id` taken from the sender envelope, a decimal integer timestamp, and single spaces around each `|`.
   5. The envelope is still signed, so the receiver can authenticate the sender independently of the encryption.
5. Replay and duplicates
   1. Every device packet carries a persisted `seq`. Receivers keep `highest_seq` plus a 64-bit window per sender and drop old or duplicate values.
   2. Message IDs are UUIDv4 and checked against a 20,000-entry seen window. The inner ID of a relayed group message is checked too.
   3. Timestamps are display and history metadata only. The LAN has no trusted time source, so timestamps are never used for security decisions.
   4. `highest_seq` is persisted per sender; the 64-bit window may be rebuilt in memory after a restart.
6. Abuse
   1. DM requests must be accepted before messages are shown.
   2. A `dm-message` is dropped unless the conversation is `active`. An attacker cannot skip the request step.
   3. A `dm-ack` is accepted only when its `public_id` is the intended recipient and its `ack_message_id` matches an outgoing message in `sent` state.
   4. A DM packet is accepted only when `target_id` is the local public ID and `public_id` is the conversation peer.
   5. A local block list hides and rejects blocked public IDs before a request is created.
   6. Group messages from blocked IDs are hidden.
7. Limitations
   1. No forward secrecy in v1: the same static keypairs are reused for every conversation.
   2. The tracker can deny or misdirect lookups, but it cannot read DMs or forge messages.
   3. Anyone in the subnet can observe group traffic.
   4. File contents and avatars are not encrypted in v1; they rely on the LAN.
   5. Display names are not unique. The public key is the identity.
   6. A tracker reboot loses the RAM registry until devices re-register. See tracker.md.
   7. A malicious supernode can drop, delay, or withhold university messages and history. It cannot forge a signed message. Supernodes are trusted for availability, not integrity.

# Local Storage
---

ISAR stores:

| Collection | Fields | Purpose |
|---|---|---|
| Message | `id`, `conversationId`, `senderId`, `senderName`, `senderSeq`, `content`, `timestampMs`, `channel`, `type`, `state`, `isOutgoing` | Chat history and transfer state |
| Conversation | `id`, `kind` (`vlan`, `university`, `dm`), `peerId`, `state`, `requestId`, `requestExpiresAtMs`, `lastMessageAtMs`, `unreadCount` | Chat list and pending DM request state |
| Peer | `publicId`, `encryptionKey`, `displayName`, `bio`, `avatarHash`, `lastAddress`, `lastContactAgeMs`, `isBlocked` | Profiles and lookup cache |
| SeenMessage | `messageId`, `seenAtMs` | 20,000-entry duplicate suppression window |
| ReplayState | `senderId`, `highestSeq`, `updatedAtMs` | Replay window across restarts |
| MapState | `trackerBootId`, `mapEpoch`, `localSupernodeId`, `localSupernodeAddress`, `entriesJson` | Supernode map cache |
| Identity | `signingKey`, `encryptionKey`, `seq`, `publicId`, `displayName`, `bio` | Local identity and send counter |
| PendingFile | `fileId`, `peerId`, `name`, `size`, `sha256`, `state`, `expiresAtMs` | Accepted or offered transfers |

Rules:

1. Keep the last 200 messages per conversation. Delete the oldest when the limit is exceeded.
2. Keep at least 20,000 seen message IDs. Delete the oldest first.
3. A message is written locally before it is sent. `seq` is persisted before its packet is sent.
4. DM conversation states: `requested`, `incoming`, `active`, `declined`, `unavailable`.
5. Message states: `sending`, `sent`, `delivered`, `failed`.
6. The database is local only. No collection is synchronized to a server.
7. ISAR is used through the maintained `isar_community` 3.3.x fork, which keeps the ISAR API and includes Android 16 KB page-size fixes. SQL is not part of this design.
8. If an identity record exists but `seq` is missing or zero, discard the identity and create a new one. Never reuse a public ID with a lower `seq`, because the tracker rejects it.
9. `Identity` is a singleton row. `signingKey` and `encryptionKey` store AES-GCM-wrapped private-key blobs, never raw keys. The wrapping key lives in Android Keystore; ISAR does not encrypt fields by itself. Only `publicId`, `displayName`, and `bio` are plaintext.
10. The `Identity` row is never exported or synchronized. Losing the Keystore key makes the identity unrecoverable in v1, so the user must create a new one.

# Connection Lifecycle
---

1. Startup
   1. If no identity exists, show sign-up.
   2. Open the database and load conversations and peers.
   3. Start the native socket service.
2. Tracker discovery
   1. Broadcast `WHO_IS_TRACKER?` on the local VLAN over UDP 5000 and 5001 and collect replies for 2 seconds.
   2. Try the last-known tracker address.
   3. Fall back to the optional Gist address if internet is available.
   4. Send `connection-request` to each candidate. Accept the first `connection-challenge` that verifies against the pinned tracker key and echoes the right nonce.
3. Registration
   1. `connection-request` -> `connection-challenge` -> `connection-confirm` -> `connection-response`.
   2. Retry a lost `connection-request` or `connection-challenge` every second for 10 seconds, with a fresh challenge each time. If a `connection-confirm` was sent but the response was lost, resend the identical confirm once; if that retry also gets no response, restart with a fresh challenge and a higher `seq`.
   3. On `registry-full`, show network busy and wait `retry_after_ms` before retrying. `arena-full` clears after eviction; `subnet-limit` clears only when a subnet entry leaves the map.
   4. Store the role, local supernode, `map_epoch`, and `tracker_boot_id`. If `local_supernode` is null, `university` sending is disabled until a later lookup or update provides one.
   5. Apply `supernode-update` chunks for the local subnet. A supernode assembles the full map. If the local subnet has no entry, clear `local_supernode` and disable `university` sending until a later update or lookup.
4. Sync
   1. Use `local_supernode` from the registration response.
   2. Request recent history over TCP 5002.
   3. Merge messages by ID, not by timestamp, dropping duplicates.
5. Online
   1. Start the UDP receive loop.
   2. Open the TCP listener on 5002 while the app is running.
   3. Do not start a ping timer. An idle normal node sends no periodic traffic; a supernode sends only its 60-second inventory.
6. Network change
   1. Recalculate the broadcast address.
   2. Re-register with the new subnet and prefix.
   3. Repeat history sync because the local supernode may have changed.
7. Tracker reset
   1. On `tracker-reset`, verify the pinned signature and deduplicate by `tracker_boot_id`.
   2. Clear the cached map epoch. Wait a random 0 to `TRACKER_RESET_JITTER_MS`, then re-register so the reset does not produce a registration burst.
8. Reconnect
   1. A tracker request timeout or a failed history sync is the offline signal. A missing `relay-ack` triggers `supernode-check` instead.
   2. Return to discovery with backoff: 2s, 4s, 8s, capped at 30s.
9. Shutdown
   1. Stop the receive loop.
   2. Close TCP and UDP sockets.
   3. Keep the database and identity.

# Group Chats
---

1. Channels
   1. `vlan`: broadcast inside the current subnet only.
   2. `university`: broadcast inside the subnet, then relayed by supernodes to every other subnet.
   3. Named channels are not part of v1.
2. Sending
   1. Build a `group-message` with channel, display name, text, `timestamp_ms`, `seq`, and a new message ID.
   2. Sign it and verify the serialized size. A group message must be at most 800 bytes; text is capped at 350 UTF-8 bytes.
   3. Store it locally with state `sent`.
   4. Broadcast it to port 5001 on the subnet broadcast address.
   5. For `university`, require a non-null local supernode. Wait up to 2 seconds for `relay-ack` from the local supernode. Accept it only when `public_id` is the local supernode and `ack_message_id` matches this message. A missing ack starts `supernode-check` with the tracker, rate-limited to one check per 10 seconds. Wait up to 3 seconds for `supernode-check-response`; `alive: false` clears `local_supernode` until a `supernode-update` arrives.
3. Receiving
   1. Verify the signature and the sender's `seq` window.
   2. Drop a `group-message` whose source address is outside the local subnet.
   3. Drop it if the message ID is already seen.
   4. Store and display it.
   5. If the local node is a supernode and the channel is `university`, continue with the relay rules.
4. Supernode relay
   1. On receiving a `university` message from the subnet, store it, send `relay-ack` with reason `stored`, wrap it in `broadcast-request`, and send it to every other supernode in the assembled map.
   2. Do not add `vlan` messages to the relay.
   3. On receiving a `broadcast-request`, verify that the outer `public_id` is the supernode for `origin_subnet` in the local map, verify the inner signature, verify the inner channel is `university`, add the inner ID to the seen window, broadcast the inner message to the local subnet, store it, and send `relay-ack` with reason `relayed`.
   4. A supernode that sends its own `university` message stores it, broadcasts it locally, and sends `broadcast-request` to every peer supernode. It does not ack itself and does not expect a local ack.
   5. A missing `relay-ack` for a `broadcast-request` causes one retry after 500 ms. Accept a peer ack only when `public_id` is the peer supernode and `ack_message_id` matches. If the peer is absent from the local map, the origin sends `map-request` first. Duplicates are dropped and still acknowledged.
5. History
   1. The supernode stores the last 200 messages per channel.
   2. A node requests history after registering or changing subnets. A supernode skips this step for its own subnet.
   3. Verify the response signature and that `public_id` is the local supernode. Merge by message ID, not by timestamp. Historical messages bypass the 64-packet `seq` window and rely on the seen-message window.
   4. Two failed history attempts trigger `supernode-check`.
6. Recovery
   1. Every 60 seconds, a supernode broadcasts an `inventory` for each channel in chunks of up to 10 IDs.
   2. A node accepts an `inventory` only from its local supernode, verifies the signature, collects the chunks by `inventory_id`, compares IDs, and sends `nack` with up to 20 missing IDs.
   3. The supernode replies with one `recovery-response` per message. The node accepts it only from the local supernode and verifies the inner `group-message` signature. The recovered message bypasses the 64-packet `seq` window and is deduplicated by `message_id`.
   4. If more than 20 are missing, the node uses TCP history instead.

# DMs
---

1. Starting a DM
   1. From a group message, use the stored public ID. From the DM page, the user enters a public ID.
   2. Look up the peer through the tracker.
   3. Use the returned address when `found`. If the lookup returns `found: false` or times out, use the cached `Peer.lastAddress` when present. If neither exists, show `unavailable` and stop. There is no queue in this build.
   4. Send `presence-request` to that address and wait 2 seconds for `presence-response`. On a response, update the peer's cached address to the source address of the response.
   5. No response means the peer is unavailable now. Do not create a conversation and do not queue the message.
2. Request and accept
   1. Send `dm-request` with an encrypted intro. The conversation enters `requested` and records the request message ID with `requestExpiresAtMs` set to 65 seconds ahead.
   2. If no `dm-response` arrives within 5 seconds, resend the request once with a new `message_id` and `seq`, and set `retry_of` to the request being replaced. The new ID replaces the outstanding ID. The receiver replaces the pending request for that peer rather than adding a second entry.
   3. If no response arrives within 65 seconds of the last send, mark the conversation `unavailable` and ignore any later response. There is one automatic retry only. The user may start over manually; nothing is queued.
   4. The receiver sees one incoming request per peer and accepts or declines. It sends `dm-response` with the current `request_message_id`. A retry whose `retry_of` matches an already-answered request gets the cached decision; a new request with `retry_of: null` after a decline is shown again.
   5. The requester matches `request_message_id` to the current outstanding ID before changing state. Both sides create an `active` conversation on accept.
   6. The user may cancel a pending request. The conversation becomes `unavailable`, the request ID is no longer outstanding, and a late response is ignored. No cancel packet is sent, so the receiver may still show the request until its 60-second expiry. An accept sent after the cancel is ignored; the receiver's first message then stays unacknowledged and is marked failed.
   7. An unanswered incoming request expires after 60 seconds and becomes `declined`. Accept and decline are disabled after expiry. The receiver sends no packet because the requester has already timed out. The receiver's TTL is shorter than the requester's timeout, so an accept cannot be sent after the requester has given up.
   8. A blocked ID is rejected before the request is stored.
3. Messages
   1. Encrypt the text to the peer.
   2. Send `dm-message` directly to the peer's address.
   3. The receiver checks that the conversation is `active`, decrypts, verifies, stores, and sends `dm-ack`.
   4. The sender marks the message `delivered` on ack. If no ack arrives within `DM_ACK_TIMEOUT_MS`, it marks the message `failed`; there is no automatic resend.
   5. A `dm-message` for a conversation that is not `active` is dropped silently.
4. Message states
   1. `sending`: written locally, not yet handed to the socket.
   2. `sent`: datagram written to the network.
   3. `delivered`: direct ack received.
   4. `failed`: lookup failed, peer unavailable, or send error.
5. Limits
   1. Text is capped at 384 UTF-8 bytes. The serialized DM packet is capped at 1200 bytes.
   2. Both participants must be online. Offline delivery is not implemented in this build.
6. Requests
   1. Incoming requests are stored in a Requests tab.
   2. Declined requests stay declined for that request; a new user-initiated request uses `retry_of: null` and may be shown again.
   3. Blocked IDs cannot send requests.

# Files
---

1. Offer
   1. The sender picks a file and sends `file-offer` with name, size, MIME type, SHA-256, and an expiry 10 minutes ahead.
   2. Only an active DM can carry a file offer.
   3. The receiver accepts or declines.
2. Transfer
   1. On accept, the sender opens TCP 5002.
   2. The first frame is a `file-transfer` header with the file ID, hash, target, and payload size.
   3. The sender streams the raw bytes.
   4. The receiver checks the header against the accepted offer, writes to a generated temporary path (never the supplied file name), computes SHA-256, and moves it into place only on a match.
3. Constraints
   1. Maximum file size is 200 MB in v1.
   2. Both devices must be online for the whole transfer.
   3. The receiver can decline or cancel at any time.
   4. Group file sharing is not part of v1.
   5. TCP headers are capped at 8 KB for file transfers. The receiver applies a 30-second idle timeout.
4. Errors
   1. Hash mismatch: delete the temporary file and report failure.
   2. Header or offer mismatch: close the connection and report failure.
   3. Connection drop: delete the partial file. Resume is not implemented in v1.

# Android Constraints
---

1. Permissions
   1. `INTERNET`
   2. `ACCESS_NETWORK_STATE`
   3. `ACCESS_WIFI_STATE`
   4. `CHANGE_WIFI_MULTICAST_STATE`
   5. `FOREGROUND_SERVICE`
   6. `FOREGROUND_SERVICE_REMOTE_MESSAGING`
   7. `POST_NOTIFICATIONS` on Android 13+
2. Sockets
   1. Run sockets in a native Kotlin foreground service. Dart isolates can be suspended in the background.
   2. Kotlin owns UDP/TCP sockets, framing, network callbacks, and the foreground service. Dart owns protocol logic, crypto, ISAR, and UI.
   3. Kotlin and Dart communicate over a `MethodChannel` for commands and an `EventChannel` for inbound packets. The native side keeps a bounded 512-packet queue while the UI engine is detached and drops the oldest group message first.
   4. Acquire a `MulticastLock` before opening the broadcast/multicast listener. Broadcast may work without it, but the lock is acquired for consistency.
   5. Register a network callback with `ConnectivityManager.registerDefaultNetworkCallback()` and handle `onLinkPropertiesChanged`, `onLost`, and `onAvailable`. Read `LinkProperties.linkAddresses` for the IPv4 address and prefix, and derive the broadcast address from the matching `InterfaceAddress`. Do not use deprecated `WifiInfo.getIpAddress()` or `WifiManager` for addressing.
   6. On a prefix, interface, or address change, recalculate the broadcast address and re-register with the new `subnet` and `prefix`.
3. Bulk transfers
   1. UDP packets and TCP control headers cross the platform channel. File and avatar payload bytes never do.
   2. For an inbound file or avatar frame, Kotlin reads the header, pauses the socket, and forwards the header to Dart. Dart validates it against the accepted offer and answers within 5 seconds; otherwise Kotlin closes the connection. On accept, Kotlin streams the payload to a generated temporary path, computes SHA-256, and emits progress and a final path/hash event. Dart verifies the hash and tells Kotlin to commit the file or delete it.
   3. For an outbound file, Dart passes the path and metadata. Kotlin opens TCP 5002, sends the signed header, streams the bytes, computes SHA-256 and progress, and reports completion or failure.
   4. A `history-response` is capped at 1 MB. Kotlin forwards the header and body to Dart as one event. A larger frame closes the connection.
   5. TCP bulk data never enters the 512-packet UDP queue.
4. Background
   1. Use `FOREGROUND_SERVICE_REMOTE_MESSAGING`, not `FOREGROUND_SERVICE_DATA_SYNC`. Android 15+ limits `dataSync` to 6 hours per 24 hours and calls `Service.onTimeout()`.
   2. Handle `onTimeout()` by closing sockets, posting a notification, and restarting the service when the app returns to the foreground.
   3. Show a persistent notification while connected.
   4. Do not promise background delivery. The OS and OEM battery policies can kill the service.
   5. Reconnect on resume.
5. Battery
   1. There is no heartbeat. An idle normal node sends no periodic traffic.
   2. A supernode broadcasts an inventory every 60 seconds per channel; that is the only periodic traffic.
   3. Do not add a presence timer to replace the removed heartbeat.
6. Unverified
   1. Receiving broadcast and multicast in the background (Tests.md).
   2. Non-root ability to keep sockets alive indefinitely (Tests.md).
   3. `FOREGROUND_SERVICE_REMOTE_MESSAGING` behavior across OEM battery policies.

# Open Questions
---

1. Asynchronous DM delivery
   1. Where undelivered ciphertext waits while the receiver is offline.
   2. Whether the tracker, a supernode, or the sender's device holds the queue.
   3. TTL, quota, and eviction rules.
   4. Pull-on-connect versus push.
   5. Delivery and read receipts.
   6. This is not implemented or specified in this build.
2. Android background reliability
   1. Whether the remote-messaging foreground service survives typical OEM battery policies.
3. Tracker address changes
   1. How every device learns a new tracker IP without user action. Discovery handles only the local VLAN; the cached address and optional internet fallback cover the rest.
4. Profile pictures
   1. Avatar caching and refresh policy. The 256 KB size limit is fixed in packets.md.
5. Multiple devices
   1. Whether one identity can be active on more than one device. Not supported in v1.

## Implementation notes (2026-12-20)

- `app/lib/services/network_service.dart:303` performs challenge registration from Dart UDP sockets and removes periodic registration; `app/lib/screens/chat_screen.dart:12` exposes channels, DMs, and files as a terminal REPL.
- The Flutter build does not include the Kotlin foreground service from the Android section. Sockets live in the Dart isolate, so background reception remains pending.
