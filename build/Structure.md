
# Outline
---
1. Architecture
2. File Structure
3. Program Flow
4. Build Documents

# Architecture
---

EduChat is a serverless chat and file-sharing platform for the university network. A device takes one of three roles:

| Role | Runs on | Availability | Responsibility |
|---|---|---|---|
| Node | Android phone or desktop | While the app is running | Chat, DMs, file transfer, local history |
| SuperNode | Any registered Node, one per subnet | While that Node is running | Cross-subnet relay and subnet history |
| Tracker | ESP32 with a static IP | Always on | Registry, lookup, supernode election, bootstrap |

## Android (client.md)
1. Flutter
Use for the front-end.
2. Dart and Native Kotlin
Kotlin owns sockets, framing, the foreground service, and network callbacks. Dart owns protocol logic, crypto, ISAR, and UI. File and avatar bytes stay in Kotlin: only headers, progress, and completion events cross the platform channel. A history frame, capped at 1 MB, is forwarded whole.
3. ISAR
Use the `isar_community` 3.3.x fork. It keeps the ISAR API and includes Android 16 KB page-size fixes. Stores recent messages, DM history, known peers, the seen-message window, replay state, and the cached supernode map.

## ESP32 (tracker.md)
1. esp_eap_client.h
Handles the WPA2-Enterprise connection. `esp_wpa2.h` is deprecated in ESP-IDF 5.1+ and Arduino-ESP32 3.x.
2. sys/socket.h
Sends and receives UDP datagrams.
3. freertos/freeRTOS.h
Runs the receive loop and the paced TX queue as separate tasks. There is no presence sweep task.

## Network Model
1. Every device listens on UDP port 5001 and, when needed, TCP port 5002.
2. The tracker is the only well-known address. Everything else is discovered through it.
3. A supernode is a normal node that the tracker selects for each subnet. It relays university messages, acknowledges relay, and keeps a short history for its subnet.
4. Group messages stay inside the subnet unless their channel is `university`; those are forwarded supernode-to-supernode.
5. Direct messages and file transfers are peer-to-peer. The tracker provides address lookup, and a 2-second presence probe confirms the peer is reachable.
6. There is no heartbeat. Registration is event-driven, and liveness is checked on demand.

## Key Decisions
1. Identity is a public key, not an IP address. IP changes do not change identity.
2. The tracker is a registry, not a relay. It never stores message content.
3. Tracker traffic is UDP only. The ESP32 cannot handle TCP under load (Tests.md).
4. The tracker registry is RAM-only. The application performs no runtime flash writes for protocol state, because flash has a finite write endurance.
5. The group chat is pseudo-ephemeral: each node keeps 200 messages per conversation, each supernode keeps 200 per channel, older messages disappear.
6. Bulk data (history catch-up, files, avatars) uses TCP directly between devices, never through the tracker.
7. DMs are encrypted with X25519 + HKDF-SHA256 + XChaCha20-Poly1305 and sent directly between participants. Asynchronous delivery is an open problem and is not specified here (see client.md, Open Questions).
8. Timestamps are integer Unix milliseconds. There are no floating-point timestamps, and timestamps are never used for security.
9. Replay protection uses a persisted per-sender `seq` with a 64-packet window plus a 20,000-entry seen-message window.
10. UDP packets are capped at 1200 bytes. Group text is 350 UTF-8 bytes and the serialized group message is 800 bytes.
11. A tracker reboot loses the RAM registry. `tracker-reset` plus event-driven re-registration rebuild it; lookups miss until a device re-registers.

# File Structure
---

## Repository
```
EduChat/
├── build/                  Design documents
│   ├── Structure.md        System overview, file layout, program flow
│   ├── connections.md      Network behaviour and transport rules
│   ├── packets.md          Wire format for every packet
│   ├── client.md           Node and SuperNode behaviour
│   ├── tracker.md          ESP32 tracker behaviour
│   ├── todo.md             Phased build checklist
│   ├── Linting.md          Coding and process rules
│   ├── files.md            Canonical file registry
│   └── variable.md         Wire fields, models, and constants
├── research.md             Early network research and options
├── scripts/                Python network prototypes
│   ├── educhat_device.py   Prototype node entry point
│   ├── educhat_tracker.py  Prototype tracker
│   ├── supernode.py        Prototype supernode behaviour
│   ├── ordinary_node.py    Prototype node behaviour
│   ├── desktop_frontend/    PySide6 prototype UI and network layer
│   └── tests/              UDP/TCP, multicast, and unicast experiments
├── src/                    Desktop Python implementation
│   ├── educhat/            Protocol, identity, networking, tracker, and UI
│   └── tests/              Protocol and persistence tests
├── Tests.md                Network and platform test log
└── README.md               Project summary and roadmap
```

`files.md` is the canonical registry for added files. This tree is a guide; a new file is appended to `files.md` with a one-line reason.

## Planned Android App
```
app/
├── lib/
│   ├── main.dart
│   ├── models/
│   │   ├── message.dart
│   │   ├── conversation.dart
│   │   └── peer.dart
│   ├── services/
│   │   ├── identity_service.dart
│   │   ├── database_service.dart
│   │   ├── protocol_service.dart
│   │   ├── network_service.dart
│   │   ├── tracker_service.dart
│   │   └── file_service.dart
│   ├── screens/
│   │   ├── signup_screen.dart
│   │   ├── home_screen.dart
│   │   ├── group_chat_screen.dart
│   │   ├── dm_list_screen.dart
│   │   └── dm_screen.dart
│   └── widgets/
└── android/app/src/main/kotlin/.../EduChatService.kt
```

`EduChatService.kt` owns the sockets and the foreground service. Dart talks to it over a `MethodChannel` for commands and an `EventChannel` for inbound packets. The native side keeps a bounded 512-packet queue while the UI engine is detached. That queue carries UDP control packets only; TCP bulk payloads are streamed to disk or forwarded once and never enter the queue.

## Planned Tracker Firmware
```
firmware/
└── tracker/
    ├── main.cpp        Boot, Wi-Fi, receive loop, paced TX queue
    ├── registry.cpp    RAM-only arena and hash table
    ├── protocol.cpp    Challenge, lookup, election, map chunks
    └── crypto.cpp      Ed25519 sign and verify
```

# Program Flow
---

## Android:

### Sign-up
1. User joins - two keypairs are generated: Ed25519 for signing and identity, X25519 for DM encryption.
2. User selects username, bio and profile picture.
3. User gets access to Chat interfaces:
   1. Intra-VLAN Chat
   2. Uni-Wide Group Chats
   3. DMs

### Startup
1. Open ISAR, start the native socket service, and load the cached tracker address and supernode map.
2. Broadcast `WHO_IS_TRACKER?` and collect replies for 2 seconds.
3. Probe candidates and accept the first signed `connection-challenge` from the pinned tracker key.
4. Complete `connection-confirm` and store role, local supernode, `map_epoch`, and `tracker_boot_id`.
5. Sync recent history from the local supernode over TCP.
6. Send no periodic pings. Register again only on resume, network change, new tracker discovery, tracker reset, or failed request.

### Group Chats:
1. User can join any of the available group chats.
2. User can send messages, view the username and profile picture of other users.
3. Upon clicking on another user, they can see their public key, bio. Also, a send DM Request button.
4. Local messages use the `vlan` channel and never leave the subnet.
5. University messages use the `university` channel and are relayed by supernodes.
6. The sender waits up to 2 seconds for `relay-ack` for a university message. A missing ack triggers a rate-limited `supernode-check`.
7. On connect, the client asks its local supernode for recent history over TCP.

### DMs:
1. DM has a separate page where all active DMs are available.
2. Users can add DMs by public key (which will send a DM request).
3. Users can add DMs from group chats.
4. The client looks up the peer, falls back to the cached address, then sends `presence-request` and waits 2 seconds.
5. No presence response means `unavailable`; nothing is queued.
6. The receiver must accept a request before messages are exchanged.
7. Messages are encrypted to the receiver and sent directly over UDP.
8. Both participants must be online for a DM to be sent in this build. Offline delivery is not implemented yet.

### Files:
1. File sharing happens inside an active DM.
2. The receiver accepts the offer before any bytes are sent.
3. The file moves over a direct TCP connection and is verified with a SHA-256 hash.
4. The receiver checks the transfer header against the accepted offer and enforces the 8 KB header cap and 30-second idle timeout.

## SuperNode:
1. Registers with the tracker like any node; the tracker assigns the role.
2. Listens for `university` group messages on its subnet, stores them, sends `relay-ack`, and forwards them to the other supernodes.
3. Broadcasts messages received from other supernodes onto its own subnet, checks the origin supernode against its map, and sends `relay-ack`.
4. Stores the last 200 group messages per channel and serves them over TCP.
5. Broadcasts a chunked inventory of up to 10 message IDs per packet every 60 seconds.
6. Answers `supernode-probe` and accepts a `supernode-offer` when elected.
7. Sends `map-request` when its map is missing or behind.
8. Relays `tracker-reset` to its subnet and peer supernodes.

## Tracker:
1. Boots with a static address, picks a random `tracker_boot_id`, and broadcasts the signed `tracker-reset` three times.
2. Accepts challenge-based registration and maintains the RAM-only device registry.
3. Answers lookups by public key with address, subnet, role, and last-contact age.
4. Selects one supernode per subnet and replaces it only after an on-demand probe fails.
5. Never stores messages, never relays chat traffic, and never writes protocol state to flash.

# Build Documents
---

| File | Purpose |
|---|---|
| `Structure.md` | System map, file layout, program flow, key decisions |
| `connections.md` | VLAN behaviour, discovery, presence, transports, ports, failures |
| `packets.md` | Common envelope, every packet type, TCP framing, registry row |
| `client.md` | Node and SuperNode behaviour, storage, DMs, files, Android |
| `tracker.md` | ESP32 registry, presence, protocol, security, hardware, recovery |
| `todo.md` | Phased implementation checklist and deferred items |
| `Linting.md` | Formatting, git, and documentation rules |
| `files.md` | Canonical registry of files and why each exists |
| `variable.md` | Wire fields, models, and configuration constants |
| `research.md` | Early network research and rejected options |
