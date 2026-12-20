# File Registry
---

`Structure.md` is the guide. This file is the canonical registry for every file in the project and for every file added during implementation. Append new files at the end of the matching table with a one-line reason and update the tree.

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

## Flutter App (app/)

| File | Purpose | Why it exists |
|---|---|---|
| `app/pubspec.yaml` | Flutter dependencies and metadata | Declares the mobile/desktop Flutter client package |
| `app/lib/main.dart` | App bootstrap, setup flow, and terminal palette | Entry point with the Aether-inspired dark UI |
| `app/lib/models/message.dart` | Message model | Shared text/file message shape for UI and storage |
| `app/lib/services/constants.dart` | Wire constants for Dart | Keeps Flutter values aligned with `variable.md` |
| `app/lib/services/canonical_json.dart` | Canonical JSON encoder/decoder in Dart | Matches packet signing bytes across languages |
| `app/lib/services/identity_service.dart` | Ed25519/X25519 identity create/load/seq | Owns device identity on Flutter clients |
| `app/lib/services/store_service.dart` | JSON-backed messages, peers, conversations, and seen IDs | Persists state on device |
| `app/lib/services/network_service.dart` | UDP registration/DMs/files and TCP framing | Full online client transport path for Flutter |
| `app/lib/screens/chat_screen.dart` | Terminal-like channel and DM REPL | Mirrors the desktop terminal UX on mobile/desktop |
| `app/android/app/src/main/AndroidManifest.xml` | Android permissions and launcher entry | Enables LAN sockets and multicast on Android |
| `app/android/app/build.gradle.kts` | Android build metadata | Removes placeholder IDs and keeps release signing explicit |
| `app/test/canonical_json_test.dart` | Dart canonical JSON tests | Guards cross-language signature bytes |

## Tracker Firmware (ESP32)

| File | Purpose | Why it exists |
|---|---|---|
| `firmware/tracker/tracker.ino` | Boot, Wi-Fi, UDP receive loop, registry, and protocol handlers | RAM-only ESP32 tracker entry point |
| `firmware/tracker/crypto_util.cpp` | Base64, UUIDv4, and canonical JSON helpers | Shared signature and identifier utilities |
| `firmware/tracker/crypto_util.h` | Crypto utility declarations | Keeps helper contracts in one place |
| `firmware/tracker/platformio.ini` | PlatformIO build flags and dependencies | Supplies Wi-Fi and tracker key provisioning at build time |
| `firmware/tracker/README.md` | Firmware build and behaviour notes | Explains deployment and RAM-only guarantees |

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
| `src/tests/test_protocol_limits.py` | Serialized packet size-limit tests | Confirms wire packets stay under UDP caps |
| `src/tests/test_sequence_and_limits.py` | Receive-path replay/seen integration tests | Covers client-side seq window and duplicate-ID handling |
| `src/tests/test_protocol_behaviors.py` | Relay, DM, presence, reset, and tracker-state behavior tests | Covers in-memory protocol outcomes without hardware |
| `src/tests/test_recovery_and_relay.py` | Two-subnet relay, history catch-up, and inventory recovery tests | Covers map freshness, TCP catch-up, and NACK recovery without hardware |
| `src/tests/test_tracker_recovery.py` | Tracker reset broadcast and no-heartbeat supernode failover tests | Covers tracker reboot recovery and election without hardware |

## Rule

When a new file is added, append a row with the path, a one-line purpose, and a one-line reason. If a file can live inside an existing file without mixing responsibilities, do that instead.
