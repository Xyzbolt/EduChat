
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
- [ ] Add cross-language canonical-JSON and packet-size tests to Tests.md — packet-size tests are automated; Kotlin/C++ fixtures remain pending

# Phase 1 - Local VLAN Chat
---

- [x] Implement the canonical JSON encoder/decoder (packets.md, Common Envelope) (76a7f47)
- [x] Implement Ed25519 sign and verify for packets (client.md, Security) (76a7f47)
- [x] Implement the persisted `seq` replay window of 64 packets per sender (packets.md, Replay and ordering) (76a7f47)
- [x] Implement the 20,000-entry seen-message window (client.md, Security) (76a7f47)
- [x] Enforce the 350-byte group text and 800-byte serialized message limits (packets.md, Size limits) (76a7f47)
- [x] Bind UDP 5001 and enable broadcast on the active interface (connections.md, Intra V-LAN) (8cf287d)
- [x] Compute the subnet broadcast address at startup and on network change (connections.md, Intra V-LAN) (8cf287d)
- [x] Send a signed `group-message` on the `vlan` channel (packets.md, Group Chat) (8cf287d)
- [x] Receive, verify, deduplicate, and display `vlan` messages (client.md, Group Chats) (8cf287d)
- [x] Persist the last 200 messages per conversation in ISAR (client.md, Local Storage) (8cf287d) — desktop uses JSON storage
- [x] Add protocol tests: duplicate IDs, bad signatures, malformed JSON, oversized datagrams, out-of-order `seq` (15413bb)

# Phase 2 - Identity and Security
---

- [x] Generate Ed25519 signing keys and X25519 encryption keys at sign-up (client.md, Security) (8cf287d)
- [ ] Store private keys encrypted at rest with a Keystore-held key (client.md, Security) — desktop stores raw keys (Keystore is Android-specific)
- [x] Persist the send `seq` before every packet (packets.md, Replay and ordering) (8cf287d)
- [ ] Add the public ID and fingerprint to the profile screen (client.md, Security) — not yet in UI
- [x] Pin the tracker public key in the app (tracker.md, Security) (8cf287d)
- [x] Reject unsigned or wrong-key tracker responses (tracker.md, Security) (8cf287d)
- [x] Implement X25519 + HKDF-SHA256 + XChaCha20-Poly1305 with 24-byte nonces (client.md, Security) (76a7f47)
- [x] Verify the canonical AAD string against the shared test vector (packets.md, DMs) (76a7f47)

# Phase 3 - Tracker
---

- [x] Bring the Python tracker in line with packets.md (scripts/educhat_tracker.py) (8cf287d)
- [x] Implement challenge registration: request, challenge, confirm, response (packets.md, Registration) (8cf287d)
- [x] Implement the RAM-only registry arena and report capacity/used (tracker.md, Registry) (8cf287d)
- [x] Remove all runtime flash writes for protocol state from the tracker path (tracker.md, Hardware Constraints) (8cf287d)
- [x] Validate `subnet/prefix` and reject host bits, `0.0.0.0/8`, loopback, link-local, multicast, and reserved ranges (tracker.md, Security) (8cf287d)
- [x] Implement `lookup-request` / `lookup-response` with `last_contact_age_ms` (packets.md, Lookup) (8cf287d)
- [x] Implement `supernode-check`, `supernode-probe`, `supernode-offer`, and `supernode-accept` (tracker.md, Protocol) (8cf287d)
- [x] Implement `map_epoch`, `map-request`, and chunked `supernode-update` (packets.md, SuperNode) (8cf287d)
- [x] Implement `tracker-reset` and the supernode relay (packets.md, tracker-reset) (8cf287d)
- [x] Implement `WHO_IS_TRACKER?` / `TRACKER_IS` discovery with candidate probing (connections.md, Discovery) (8cf287d)
- [x] Add the last-known-address fallback in the client (connections.md, Discovery) (8cf287d)
- [x] Test tracker reboot: registry is empty, reset is broadcast, devices re-register, lookups miss until then (tracker.md, Failure and Recovery) (f5de3bd)
- [x] Test supernode failover after a missing relay ack, without any heartbeat (tracker.md, Failure and Recovery) (f5de3bd) — probe timeout → election → offer/accept → new supernode verified; no heartbeat used
- [x] Test registry eviction, `registry-full` with `retry_after_ms`, and the `arena-full` / `subnet-limit` reasons (tracker.md, Registry) (ae933bf)

# Phase 4 - University Channel
---

- [x] Supernode relays `university` messages to all other supernodes (client.md, Group Chats) (8cf287d)
- [x] Supernode sends `relay-ack` and sender waits 2 seconds (packets.md, relay-ack) (8cf287d)
- [x] Receiving supernode verifies the outer supernode, inner signature, and rebroadcasts onto its subnet (packets.md, broadcast-request) (8cf287d)
- [x] Add the inner message ID to the seen window before rebroadcasting (client.md, Group Chats) (8cf287d)
- [x] Supernode relays its own `university` messages without acking itself (client.md, Group Chats) (8cf287d)
- [x] `vlan` messages never cross a subnet (client.md, Group Chats) (8cf287d)
- [x] Loop prevention: relayed messages are not relayed again (client.md, Group Chats) (8cf287d)
- [x] Assemble chunked `supernode-update` packets into the relay map (packets.md, supernode-update) (8cf287d)
- [x] Test two subnets exchanging university messages while local messages stay local (f71351f)

# Phase 5 - History and Recovery
---

- [x] Supernode stores the last 200 group messages per channel (client.md, SuperNode) (8cf287d)
- [x] Implement TCP `history-request` / `history-response` with the 1 MB header cap (packets.md, TCP Bulk Transfer) (8cf287d)
- [x] Merge history by message ID, not by timestamp (client.md, Group Chats) (8cf287d)
- [x] Implement the 60-second chunked `inventory` broadcast with 10 IDs per chunk (packets.md, Recovery) (f71351f)
- [x] Implement `nack` and `recovery-response` (packets.md, Recovery) (f71351f)
- [x] Fall back to TCP history when more than 20 messages are missing (client.md, Recovery) (f71351f)
- [x] Test a fresh node joining an active subnet and catching up (f71351f)

# Phase 6 - DMs (Online)
---

- [x] Look up a peer by public ID before sending a DM (packets.md, Lookup) (156ea88)
- [x] Send `presence-request` and wait 2 seconds for `presence-response` (packets.md, presence-request) (156ea88)
- [x] Handle `found: false` or no presence response with an `unavailable` state; no queueing (client.md, DMs) (156ea88)
- [ ] Implement `profile-request` / `profile-response` with nonce correlation (packets.md, Profiles)
- [x] Implement `dm-request` and `dm-response` with accept/decline and `request_message_id` (packets.md, DMs) (156ea88)
- [ ] Implement the one retry, 65-second timeout, cancel, and 60-second incoming request expiry (client.md, DMs)
- [x] Implement XChaCha20-Poly1305 encryption with the 384-byte text cap (client.md, DMs) (76a7f47)
- [x] Drop `dm-message` unless the conversation is `active` (client.md, Security) (156ea88)
- [x] Implement `dm-ack`, verify the recipient and ack ID, and the `delivered` state (packets.md, dm-ack) (156ea88)
- [ ] Add the DM list, request screen, and active conversation screen (Structure.md, Program Flow)
- [ ] Test tampering, wrong recipient, replay, duplicate delivery, and an offline peer
- [x] Asynchronous delivery is intentionally not part of this phase (see Deferred) (156ea88) — online-only DMs

# Phase 7 - File Sharing
---

- [x] Implement `file-offer`, `file-accept`, and `file-decline` with a 10-minute expiry (packets.md, Files) (156ea88)
- [x] Open TCP 5002 and send the `file-transfer` frame (packets.md, TCP Bulk Transfer) (156ea88)
- [x] Verify `public_id`, `target_id`, `file_id`, `payload_size`, and `sha256` against the accepted offer (client.md, Files) (156ea88)
- [x] Enforce the 8 KB header cap and 30-second idle timeout (packets.md, TCP Bulk Transfer) (156ea88)
- [x] Stream to a temporary file and verify SHA-256 before keeping it (client.md, Files) (156ea88)
- [x] Enforce the 200 MB limit and reject invalid sizes (client.md, Files) (156ea88)
- [ ] Add progress, cancel, and failure states (client.md, Files)
- [ ] Test interrupted transfer, hash mismatch, header mismatch, and peer disconnect

# Phase 8 - Android App
---

- [x] Create the Flutter project using the `app/` tree in Structure.md (0767f85)
- [ ] Use the `isar_community` 3.3.x ISAR fork and the collections in client.md (client.md, Local Storage)
- [ ] Implement sign-up with username, bio, and optional avatar
- [ ] Implement the group chat, DM list, DM request, and DM screens (Structure.md, Program Flow) — tab UI and tappable username DM action added in 4e3e0ad; DM request screen and native service still pending
- [ ] Implement the native Kotlin foreground service for sockets (client.md, Android Constraints)
- [ ] Implement the `MethodChannel` command path and `EventChannel` packet path with a 512-packet queue (Structure.md, Planned Android App)
- [ ] Implement the `ConnectivityManager` callback and re-register on prefix changes (client.md, Android Constraints)
- [ ] Stream TCP file/avatar payloads in Kotlin and forward only headers, progress, and completion (client.md, Android Constraints)
- [ ] Use `FOREGROUND_SERVICE_REMOTE_MESSAGING` and handle `onTimeout()` (client.md, Android Constraints)
- [ ] Acquire `MulticastLock` and handle network changes (client.md, Android Constraints)
- [ ] Request and verify all permissions in client.md
- [x] Remove every heartbeat or presence timer from the client (client.md, Roles) (d213afa, f6b8c3f)
- [x] Change tracker address/key from the in-app info panel (Structure.md, Program Flow) (3bf1a04)
- [ ] Persist state across app restart and reconnect on resume — Dart state persists; a lifecycle resume hook is not wired
- [ ] Test foreground and background packet reception (Tests.md, Android) — needs a device; emulator graphics crash avoided by disabling Impeller in 273f399

# Phase 9 - ESP32 Tracker
---

- [x] Port the tracker to C++ using the 92-byte `DeviceRecord` in packets.md (7c544e8, 5a40a0b)
- [ ] Verify Ed25519 signing and verification performance on the ESP32
- [ ] Connect with WPA2-Enterprise using `esp_eap_client.h` and reconnect after link loss (tracker.md, Hardware Constraints) — implemented; hardware test pending
- [ ] Allocate the registry arena from free heap and report `registry_capacity` (tracker.md, Registry) — implemented; hardware test pending
- [x] Remove every runtime flash write for protocol state from the tracker path (tracker.md, Hardware Constraints) (7c544e8)
- [x] Use `esp_timer` monotonic milliseconds for all ages and reject wall-clock code (tracker.md, Hardware Constraints) (7c544e8)
- [ ] Sign each `supernode-update` once and pace sends through a FreeRTOS TX queue (tracker.md, Protocol)
- [x] Implement the fixed 512-slot rate limiter and the cheap-check-first order (tracker.md, Security) (7c544e8) — hardware flood test pending
- [ ] Implement fixed-pool JSON parsing and preallocated Ed25519 contexts with no receive-path heap allocation (tracker.md, Hardware Constraints) — `StaticJsonDocument` is fixed; response `String` temporaries still allocate
- [x] Implement the 64-slot challenge table with a 10-second TTL (packets.md, connection-challenge) (7c544e8, 5a40a0b)
- [x] Implement `tracker-reset` and the on-demand election flow (tracker.md, Protocol) (7c544e8) — direct candidate promotion; probe/offer handshake pending
- [ ] Test a full arena, eviction, and `registry-full` handling (tracker.md, Registry)
- [ ] Measure power draw and stability over 24 hours

# Phase 10 - Release
---

- [ ] Complete every applicable item in Tests.md
- [ ] Run a two-VLAN demo with at least one supernode per VLAN
- [ ] Verify the four README features plus tracker discovery: local chat, university chat, DMs, files
- [ ] Verify a tracker reboot and recovery without flash or heartbeats
- [ ] Write a user setup guide (tracker address, Wi-Fi, permissions) — tracker/Wi-Fi/emulator guidance in a094926, in-app tracker changes in 1bce8b3; permissions checklist still pending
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
