
# File Registry
---

`Structure.md` is the guide. This file is the canonical registry for every file in the project and for every file added during implementation. Append new files at the end of the matching table with a one-line reason.

## Repository and Build Documents

| File | Purpose | Why it exists |
|---|---|---|
| `README.md` | Project summary, roadmap, limitations | Entry point for new readers |
| `Tests.md` | Network, protocol, Android, and ESP32 test log | Tracks what has actually been verified |
| `research.md` | Early network research and rejected options | Preserves context for design choices |
| `build/Structure.md` | System map, file layout, program flow | Top-level architecture |
| `build/connections.md` | VLAN behaviour, discovery, presence, transports, ports, failures | Network rules in one place |
| `build/packets.md` | Common envelope and every packet type | Single wire contract |
| `build/client.md` | Node and SuperNode behaviour, storage, DMs, files, Android | Client implementation guide |
| `build/tracker.md` | ESP32 registry, protocol, security, hardware, recovery | Tracker implementation guide |
| `build/todo.md` | Phased implementation checklist | Tracks build order and deferred work |
| `build/Linting.md` | Formatting, git, documentation, platform rules | Process contract |
| `build/files.md` | This registry | Prevents unreferenced files and duplicate responsibilities |
| `build/variable.md` | Wire fields, models, and constants | Prevents cross-language naming and unit drift |

## Prototypes

| File | Purpose | Why it exists |
|---|---|---|
| `scripts/educhat_device.py` | Prototype node entry point | Tests the first end-to-end device flow |
| `scripts/educhat_tracker.py` | Prototype tracker | Exercises registration, lookup, and discovery |
| `scripts/supernode.py` | Prototype supernode | Exercises relay and history behaviour |
| `scripts/ordinary_node.py` | Prototype normal node | Exercises the client without supernode duties |
| `scripts/desktop_frontend/` | PySide6 prototype UI and network layer | Validates the desktop interaction model |
| `scripts/tests/` | UDP/TCP, multicast, and unicast experiments | Keeps throwaway experiments out of the app tree |

## Planned Android App

| File | Purpose | Why it exists |
|---|---|---|
| `app/lib/main.dart` | Flutter entry point | Starts the app and the native service |
| `app/lib/models/message.dart` | Message model | Shared chat and transfer state |
| `app/lib/models/conversation.dart` | Conversation model | DM state and unread counts |
| `app/lib/models/peer.dart` | Peer model | Cached profiles and addresses |
| `app/lib/services/identity_service.dart` | Ed25519/X25519 keys and `seq` | Identity and replay counter |
| `app/lib/services/database_service.dart` | ISAR setup and queries | Local persistence |
| `app/lib/services/protocol_service.dart` | Envelope, canonical JSON, signatures | Keeps wire logic out of the UI |
| `app/lib/services/network_service.dart` | UDP/TCP framing over the native channel | Dart side of the Kotlin boundary |
| `app/lib/services/tracker_service.dart` | Discovery, challenge, registration, lookup | Tracker state machine |
| `app/lib/services/file_service.dart` | Offers, transfers, hashes | File lifecycle |
| `app/lib/screens/signup_screen.dart` | Key generation and profile setup | First-run flow |
| `app/lib/screens/home_screen.dart` | Chat list | Main navigation |
| `app/lib/screens/group_chat_screen.dart` | VLAN and university channels | Group chat |
| `app/lib/screens/dm_list_screen.dart` | Active DMs and requests | DM entry point |
| `app/lib/screens/dm_screen.dart` | One-to-one conversation | DM messages and files |
| `app/android/app/src/main/kotlin/.../EduChatService.kt` | Sockets, foreground service, MethodChannel/EventChannel | Android keeps sockets alive outside Dart isolates |

## Planned Tracker Firmware

| File | Purpose | Why it exists |
|---|---|---|
| `firmware/tracker/main.cpp` | Boot, Wi-Fi, receive loop, TX queue | ESP32 entry point |
| `firmware/tracker/registry.cpp` | RAM arena and hash table | Protocol state never touches flash |
| `firmware/tracker/protocol.cpp` | Packet parse, challenge, lookup, election | Keeps wire logic testable |
| `firmware/tracker/crypto.cpp` | Ed25519 verify and sign | Pinned tracker identity |

## Desktop Python Implementation

| File | Purpose | Why it exists |
|---|---|---|
| `src/educhat/__init__.py` | Package marker and version | Makes `educhat` importable as one installable tree |
| `src/educhat/__main__.py` | `python -m educhat` entry point | Starts the desktop client without a wrapper script |
| `src/educhat/app.py` | CLI arguments and application bootstrap | Separates launch configuration from the Qt window |
| `src/educhat/canonical.py` | Canonical JSON encoder, decoder, and validators | Keeps signature bytes identical across languages |
| `src/educhat/constants.py` | Wire constants from `variable.md` | Prevents protocol values from drifting in code |
| `src/educhat/crypto.py` | Ed25519, X25519, HKDF, and XChaCha20-Poly1305 | Centralises the security primitives |
| `src/educhat/envelope.py` | Device and tracker envelopes, signing, and verification | Keeps wire framing out of networking code |
| `src/educhat/replay.py` | 64-packet sequence window and 20,000-ID seen window | Enforces replay and duplicate rules in one place |
| `src/educhat/identity.py` | Local keypairs, profile, and persisted send sequence | Owns the long-lived device identity |
| `src/educhat/paths.py` | Application data locations | Keeps identity and state discoverable across platforms |
| `src/educhat/storage.py` | Messages, peers, replay hints, and map cache | Desktop persistence without an ISAR dependency |
| `src/educhat/network.py` | Interface discovery, UDP sockets, and TCP framing | Holds all socket-level behaviour |
| `src/educhat/client.py` | Node and supernode state machine | Implements registration, chat, relay, history, and reset handling |
| `src/educhat/tracker.py` | RAM-only tracker and election protocol | Provides the pinned registry used by the desktop build |
| `src/educhat/ui/__init__.py` | UI package marker | Marks the terminal layer as a separate tree |
| `src/educhat/ui/terminal.py` | Minimal terminal chat interface | Clean asyncio/rich TUI replacing PySide6 |
| `src/tests/__init__.py` | Test package marker | Allows `unittest` discovery from `src` |
| `src/tests/test_canonical.py` | Canonical JSON, signature, and size-limit tests | Covers the shared envelope contract |
| `src/tests/test_crypto.py` | X25519, HKDF, XChaCha, and AAD tests | Covers DM cryptography and nonce rules |
| `src/tests/test_identity.py` | Identity and `seq` persistence tests | Covers restart and counter safety |
| `src/tests/test_replay.py` | Sequence and seen-window tests | Covers duplicate and out-of-order rules |
| `src/tests/test_storage.py` | Local message and state tests | Covers desktop persistence |
| `src/tests/test_tracker.py` | Registration, lookup, and subnet tests | Covers challenge and registry validation |

## Rule

When a new file is added, append a row with the path, a one-line purpose, and a one-line reason. If a file can live inside an existing file without mixing responsibilities, do that instead.

## Flutter App (app/)

| File | Purpose | Why it exists |
|---|---|---|
| `app/pubspec.yaml` | Flutter dependencies and metadata | Declares the mobile/desktop Flutter client package |
| `app/lib/main.dart` | App bootstrap and identity/setup flow | Entry point for the Flutter client |
| `app/lib/models/message.dart` | Chat message model | Shared message shape for UI and storage |
| `app/lib/services/constants.dart` | Wire constants for Dart | Keeps Flutter values aligned with `variable.md` |
| `app/lib/services/canonical_json.dart` | Canonical JSON encoder/decoder in Dart | Matches packet signing bytes across languages |
| `app/lib/services/identity_service.dart` | Ed25519/X25519 identity create/load/seq | Owns device identity on Flutter clients |
| `app/lib/services/store_service.dart` | JSON-backed local message store | Persists recent channel messages on device |
| `app/lib/services/network_service.dart` | UDP registration and group-message client | Minimal LAN group-chat network path for Flutter |
| `app/lib/screens/chat_screen.dart` | Minimal group chat screen | Terminal-like dark chat UI for VLAN/university channels |
