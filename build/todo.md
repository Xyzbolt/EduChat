
# Outline
---
1. Rules
2. Phase 0 - Documentation and Tests
3. Phase 1 - Local VLAN Chat
4. Phase 2 - Identity and Security
5. Phase 3 - Tracker
6. Phase 4 - University Channel
7. Phase 5 - History and Recovery
8. Phase 6 - DMs (Online)
9. Phase 7 - File Sharing
10. Phase 8 - Android App
11. Phase 9 - ESP32 Tracker
12. Phase 10 - Release
13. Deferred

# Rules
---

1. One checkbox is one testable outcome.
2. When a box is completed, add the short commit hash in parentheses.
3. Reference the spec section that defines the work.
4. Do not check a box until the matching test in Tests.md passes.
5. Leave blocked items unchecked and add a short reason.

# Phase 0 - Documentation and Tests
---

- [x] Write initial build outlines (5f0924a)
- [x] Verify UDP broadcast and multicast inside a VLAN (Tests.md, 2026-11-30)
- [x] Verify UDP and TCP p2p across VLANs (Tests.md, 2026-11-30)
- [x] Create `files.md` and `variable.md` (834b4aa)
- [ ] Review and freeze this document set
- [ ] Freeze packet schema v1 and the canonical-JSON test vector (packets.md)
- [ ] Add cross-language canonical-JSON and packet-size tests to Tests.md

# Phase 1 - Local VLAN Chat
---

- [ ] Implement the canonical JSON encoder/decoder (packets.md, Common Envelope)
- [ ] Implement Ed25519 sign and verify for packets (client.md, Security)
- [ ] Implement the persisted `seq` replay window of 64 packets per sender (packets.md, Replay and ordering)
- [ ] Implement the 20,000-entry seen-message window (client.md, Security)
- [ ] Enforce the 350-byte group text and 800-byte serialized message limits (packets.md, Size limits)
- [ ] Bind UDP 5001 and enable broadcast on the active interface (connections.md, Intra V-LAN)
- [ ] Compute the subnet broadcast address at startup and on network change (connections.md, Intra V-LAN)
- [ ] Send a signed `group-message` on the `vlan` channel (packets.md, Group Chat)
- [ ] Receive, verify, deduplicate, and display `vlan` messages (client.md, Group Chats)
- [ ] Persist the last 200 messages per conversation in ISAR (client.md, Local Storage)
- [ ] Add protocol tests: duplicate IDs, bad signatures, malformed JSON, oversized datagrams, out-of-order `seq`

# Phase 2 - Identity and Security
---

- [ ] Generate Ed25519 signing keys and X25519 encryption keys at sign-up (client.md, Security)
- [ ] Store private keys encrypted at rest with a Keystore-held key (client.md, Security)
- [ ] Persist the send `seq` before every packet (packets.md, Replay and ordering)
- [ ] Add the public ID and fingerprint to the profile screen (client.md, Security)
- [ ] Pin the tracker public key in the app (tracker.md, Security)
- [ ] Reject unsigned or wrong-key tracker responses (tracker.md, Security)
- [ ] Implement X25519 + HKDF-SHA256 + XChaCha20-Poly1305 with 24-byte nonces (client.md, Security)
- [ ] Verify the canonical AAD string against the shared test vector (packets.md, DMs)

# Phase 3 - Tracker
---

- [ ] Bring the Python tracker in line with packets.md (scripts/educhat_tracker.py)
- [ ] Implement challenge registration: request, challenge, confirm, response (packets.md, Registration)
- [ ] Implement the RAM-only registry arena and report capacity/used (tracker.md, Registry)
- [ ] Remove all runtime flash writes for protocol state from the tracker path (tracker.md, Hardware Constraints)
- [ ] Validate `subnet/prefix` and reject host bits, `0.0.0.0/8`, loopback, link-local, multicast, and reserved ranges (tracker.md, Security)
- [ ] Implement `lookup-request` / `lookup-response` with `last_contact_age_ms` (packets.md, Lookup)
- [ ] Implement `supernode-check`, `supernode-probe`, `supernode-offer`, and `supernode-accept` (tracker.md, Protocol)
- [ ] Implement `map_epoch`, `map-request`, and chunked `supernode-update` (packets.md, SuperNode)
- [ ] Implement `tracker-reset` and the supernode relay (packets.md, tracker-reset)
- [ ] Implement `WHO_IS_TRACKER?` / `TRACKER_IS` discovery with candidate probing (connections.md, Discovery)
- [ ] Add the last-known-address fallback in the client (connections.md, Discovery)
- [ ] Test tracker reboot: registry is empty, reset is broadcast, devices re-register, lookups miss until then (tracker.md, Failure and Recovery)
- [ ] Test supernode failover after a missing relay ack, without any heartbeat (tracker.md, Failure and Recovery)
- [ ] Test registry eviction, `registry-full` with `retry_after_ms`, and the `arena-full` / `subnet-limit` reasons (tracker.md, Registry)

# Phase 4 - University Channel
---

- [ ] Supernode relays `university` messages to all other supernodes (client.md, Group Chats)
- [ ] Supernode sends `relay-ack` and sender waits 2 seconds (packets.md, relay-ack)
- [ ] Receiving supernode verifies the outer supernode, inner signature, and rebroadcasts onto its subnet (packets.md, broadcast-request)
- [ ] Add the inner message ID to the seen window before rebroadcasting (client.md, Group Chats)
- [ ] Supernode relays its own `university` messages without acking itself (client.md, Group Chats)
- [ ] `vlan` messages never cross a subnet (client.md, Group Chats)
- [ ] Loop prevention: relayed messages are not relayed again (client.md, Group Chats)
- [ ] Assemble chunked `supernode-update` packets into the relay map (packets.md, supernode-update)
- [ ] Test two subnets exchanging university messages while local messages stay local

# Phase 5 - History and Recovery
---

- [ ] Supernode stores the last 200 group messages per channel (client.md, SuperNode)
- [ ] Implement TCP `history-request` / `history-response` with the 1 MB header cap (packets.md, TCP Bulk Transfer)
- [ ] Merge history by message ID, not by timestamp (client.md, Group Chats)
- [ ] Implement the 60-second chunked `inventory` broadcast with 10 IDs per chunk (packets.md, Recovery)
- [ ] Implement `nack` and `recovery-response` (packets.md, Recovery)
- [ ] Fall back to TCP history when more than 20 messages are missing (client.md, Recovery)
- [ ] Test a fresh node joining an active subnet and catching up

# Phase 6 - DMs (Online)
---

- [ ] Look up a peer by public ID before sending a DM (packets.md, Lookup)
- [ ] Send `presence-request` and wait 2 seconds for `presence-response` (packets.md, presence-request)
- [ ] Handle `found: false` or no presence response with an `unavailable` state; no queueing (client.md, DMs)
- [ ] Implement `profile-request` / `profile-response` with nonce correlation (packets.md, Profiles)
- [ ] Implement `dm-request` and `dm-response` with accept/decline and `request_message_id` (packets.md, DMs)
- [ ] Implement the one retry, 65-second timeout, cancel, and 60-second incoming request expiry (client.md, DMs)
- [ ] Implement XChaCha20-Poly1305 encryption with the 384-byte text cap (client.md, DMs)
- [ ] Drop `dm-message` unless the conversation is `active` (client.md, Security)
- [ ] Implement `dm-ack`, verify the recipient and ack ID, and the `delivered` state (packets.md, dm-ack)
- [ ] Add the DM list, request screen, and active conversation screen (Structure.md, Program Flow)
- [ ] Test tampering, wrong recipient, replay, duplicate delivery, and an offline peer
- [ ] Asynchronous delivery is intentionally not part of this phase (see Deferred)

# Phase 7 - File Sharing
---

- [ ] Implement `file-offer`, `file-accept`, and `file-decline` with a 10-minute expiry (packets.md, Files)
- [ ] Open TCP 5002 and send the `file-transfer` frame (packets.md, TCP Bulk Transfer)
- [ ] Verify `public_id`, `target_id`, `file_id`, `payload_size`, and `sha256` against the accepted offer (client.md, Files)
- [ ] Enforce the 8 KB header cap and 30-second idle timeout (packets.md, TCP Bulk Transfer)
- [ ] Stream to a temporary file and verify SHA-256 before keeping it (client.md, Files)
- [ ] Enforce the 200 MB limit and reject invalid sizes (client.md, Files)
- [ ] Add progress, cancel, and failure states (client.md, Files)
- [ ] Test interrupted transfer, hash mismatch, header mismatch, and peer disconnect

# Phase 8 - Android App
---

- [ ] Create the Flutter project using the `app/` tree in Structure.md
- [ ] Use the `isar_community` 3.3.x ISAR fork and the collections in client.md (client.md, Local Storage)
- [ ] Implement sign-up with username, bio, and optional avatar
- [ ] Implement the group chat, DM list, DM request, and DM screens (Structure.md, Program Flow)
- [ ] Implement the native Kotlin foreground service for sockets (client.md, Android Constraints)
- [ ] Implement the `MethodChannel` command path and `EventChannel` packet path with a 512-packet queue (Structure.md, Planned Android App)
- [ ] Implement the `ConnectivityManager` callback and re-register on prefix changes (client.md, Android Constraints)
- [ ] Stream TCP file/avatar payloads in Kotlin and forward only headers, progress, and completion (client.md, Android Constraints)
- [ ] Use `FOREGROUND_SERVICE_REMOTE_MESSAGING` and handle `onTimeout()` (client.md, Android Constraints)
- [ ] Acquire `MulticastLock` and handle network changes (client.md, Android Constraints)
- [ ] Request and verify all permissions in client.md
- [ ] Remove every heartbeat or presence timer from the client (client.md, Roles)
- [ ] Persist state across app restart and reconnect on resume
- [ ] Test foreground and background packet reception (Tests.md, Android)

# Phase 9 - ESP32 Tracker
---

- [ ] Port the tracker to C++ using the 92-byte `DeviceRecord` in packets.md
- [ ] Verify Ed25519 signing and verification performance on the ESP32
- [ ] Connect with WPA2-Enterprise using `esp_eap_client.h` and reconnect after link loss (tracker.md, Hardware Constraints)
- [ ] Allocate the registry arena from free heap and report `registry_capacity` (tracker.md, Registry)
- [ ] Remove every runtime flash write for protocol state from the tracker path (tracker.md, Hardware Constraints)
- [ ] Use `esp_timer` monotonic milliseconds for all ages and reject wall-clock code (tracker.md, Hardware Constraints)
- [ ] Sign each `supernode-update` once and pace sends through a FreeRTOS TX queue (tracker.md, Protocol)
- [ ] Implement the fixed 512-slot rate limiter and the cheap-check-first order (tracker.md, Security)
- [ ] Implement fixed-pool JSON parsing and preallocated Ed25519 contexts with no receive-path heap allocation (tracker.md, Hardware Constraints)
- [ ] Implement the 64-slot challenge table with a 10-second TTL (packets.md, connection-challenge)
- [ ] Implement `tracker-reset` and the on-demand election flow (tracker.md, Protocol)
- [ ] Test a full arena, eviction, and `registry-full` handling (tracker.md, Registry)
- [ ] Measure power draw and stability over 24 hours

# Phase 10 - Release
---

- [ ] Complete every applicable item in Tests.md
- [ ] Run a two-VLAN demo with at least one supernode per VLAN
- [ ] Verify the four README features plus tracker discovery: local chat, university chat, DMs, files
- [ ] Verify a tracker reboot and recovery without flash or heartbeats
- [ ] Write a user setup guide (tracker address, Wi-Fi, permissions)
- [ ] Tag v1.0.0

# Deferred
---

1. Asynchronous DM delivery
   1. The design is unresolved. The problem is that a message to an offline peer needs a durable queue somewhere, and no queue location has been chosen. This build only supports DMs while both peers are online.
   2. Do not implement mailbox packets, queues, or background delivery until the design is approved.
2. Named group channels
3. Group file sharing
4. Forward secrecy and key rotation
5. History recovery from peers after supernode loss
6. DHT or bootstrap node
7. Online tracker (Supabase/Firebase)
