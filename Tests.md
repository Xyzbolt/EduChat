

# Outline
---
1. Eduroam
2. Protocol
3. Android
4. ESP-32


# Eduroam
---

## Broadcast (intra-Vlan)
- [x] Test if UDP broadcast works in a V-Lan  [completion:: 2026-11-30]
- [x] Test if UDP multicast works in a V-Lan  [completion:: 2026-11-30]
	- [x] Test if multiple nodes can send on the same multicast

## P2P (inter-Vlan)
- [x] Test if UDP works between V-Lans for p2p
- [x] Test if TCP works between V-lans for p2p
- [ ] Test for inter V-lan multicast

## Ethernet:
- [ ] Test if ethernet maintains static IP across days
  - lab 1 (10.3.33.62)
- [ ] Test if ethernet allows sockets with wifi


# Protocol
---

## Envelope and crypto:
- [ ] Canonical JSON produces identical bytes in Python, Dart, Kotlin, and C++
- [ ] Ed25519 signatures verify across all four implementations
- [ ] X25519 + HKDF-SHA256 + XChaCha20-Poly1305 decrypts across Dart and Kotlin
- [ ] A 24-byte nonce is accepted; a 12-byte nonce is rejected
- [ ] Tampered ciphertext, AAD, or signature is rejected

## Size limits:
- [ ] A 350-byte plain-ASCII group message with a 32-byte display name serializes to at most 800 bytes
- [ ] A 350-byte group message whose JSON escaping would exceed 800 bytes is rejected by the sender
- [ ] A `broadcast-request` wrapping a maximum 800-byte group message stays under 1200 bytes
- [ ] A `recovery-response` wrapping a maximum group message stays under 1200 bytes
- [ ] A 384-byte `dm-request` with a 32-byte ASCII display name and `retry_of` stays under 1200 bytes
- [ ] A display name or bio containing C0/C1 control characters is rejected
- [ ] A DM whose serialized packet would exceed 1200 bytes is rejected by the sender
- [ ] An `inventory` with 10 IDs stays under 1200 bytes
- [ ] A `nack` with 20 IDs stays under 1200 bytes
- [ ] A `supernode-update` chunk with 5 entries, maximum-length public IDs and IPv4 addresses, and a `request_nonce` stays under 1200 bytes
- [ ] The sender refuses an oversized datagram instead of fragmenting it

## Replay and ordering:
- [ ] `seq` is persisted before send and increases monotonically
- [ ] A duplicate `seq` is dropped
- [ ] An out-of-order `seq` inside the 64-packet window is accepted once
- [ ] A `seq` older than the window is dropped
- [ ] A replayed message ID is dropped against the 20,000-entry seen window
- [ ] A recovered group message older than the 64-packet `seq` window is accepted after signature and `SeenMessage` checks
- [ ] A history-response item older than the 64-packet `seq` window is accepted after signature and `SeenMessage` checks
- [ ] A duplicate recovered message ID is dropped
- [ ] A replayed `connection-confirm` with an old challenge or the wrong `public_id` is rejected
- [ ] An identical `connection-confirm` retry returns the cached `connection-response`
- [ ] A different `connection-confirm` reusing a consumed challenge is rejected
- [ ] A `connection-confirm` with `seq < last_seq` is rejected

## Discovery and registration:
- [ ] A fake `TRACKER_IS` reply is ignored because its challenge signature fails
- [ ] Collecting candidates for 2 seconds finds the real tracker
- [ ] A lost `connection-request`, challenge, or confirm is retried with a fresh challenge
- [ ] `tracker-reset` makes a device re-register
- [ ] A device that misses the reset re-registers on its next lookup
- [ ] Prefix lengths below 8 or above 30 are rejected
- [ ] A subnet with host bits set is rejected
- [ ] A source outside `subnet/prefix` is rejected
- [ ] `0.0.0.0/8`, loopback, link-local, multicast, and reserved sources are rejected

## Presence and group relay:
- [ ] A peer that answers `presence-request` within 2 seconds is reachable
- [ ] A lookup miss or timeout falls back to the cached address and still requires a signed `presence-response`
- [ ] A peer that does not answer is `unavailable` and nothing is queued
- [ ] A `university` message gets `relay-ack` from the local supernode
- [ ] A missing `relay-ack` triggers one rate-limited `supernode-check`
- [ ] A `supernode-probe` timeout starts an election
- [ ] A second `supernode-check` for the same subnet is coalesced while a probe or election is active
- [ ] A check during an active election receives `alive: false` immediately and does not start another election
- [ ] `supernode-check-response` with `alive: false` arrives immediately and the result follows in `supernode-update`
- [ ] A `supernode-check` naming a device that is not the subnet's supernode is dropped
- [ ] `supernode-offer` / `supernode-accept` promotes the next candidate
- [ ] A registration in a subnet with an election in progress is assigned `user`, not `supernode`
- [ ] The failed supernode is not offered the role in the same election
- [ ] `map_epoch` increases on every map change
- [ ] A supernode with an old map recovers with `map-request`
- [ ] A `broadcast-request` from a non-supernode is dropped
- [ ] A `broadcast-request` carrying a `vlan` message is dropped
- [ ] A `group-message` received from outside the local subnet is dropped
- [ ] A `relay-ack` from a non-supernode or for the wrong message ID is ignored
- [ ] An `inventory` or `recovery-response` from a non-supernode is ignored
- [ ] A duplicate `broadcast-request` is acknowledged but not rebroadcast
- [ ] A supernode relays its own `university` message without a self-ack
- [ ] `vlan` messages never cross a subnet

## DMs and files:
- [ ] A `dm-message` before `dm-response` accept is dropped
- [ ] A `dm-response` with the wrong `request_message_id` is ignored
- [ ] A `dm-response` for a superseded, expired, or canceled request is ignored
- [ ] A DM request with no response is retried once with a new `message_id` and `seq`
- [ ] The automatic retry sets `retry_of` to the request it replaces
- [ ] A retry whose `retry_of` matches an answered request gets the cached decision
- [ ] A new request with `retry_of: null` after a decline is shown again
- [ ] A request with `retry_of: null` for an active peer is answered accepted without creating a second conversation
- [ ] Canceling a pending request makes the conversation `unavailable` and ignores a late accept
- [ ] An unanswered incoming request expires after 60 seconds and cannot be accepted
- [ ] A repeated `dm-request` for a peer with a pending request replaces it without adding a second entry
- [ ] A DM packet with the wrong `target_id` or a sender outside the conversation is dropped
- [ ] A `presence-response` with the wrong `public_id`, `target_id`, or nonce is ignored
- [ ] A `profile-response` whose `public_id` is not `target_id` is ignored
- [ ] A `dm-ack` for the wrong recipient or wrong message ID is dropped
- [ ] A `dm-message` with no ack within 5 seconds is marked `failed`
- [ ] A late `dm-ack` after the timeout still marks the message `delivered`
- [ ] A `file-offer` from someone other than the active DM peer is dropped
- [ ] A file transfer that does not match an accepted offer is rejected
- [ ] A TCP header over 8 KB is rejected; a history header over 1 MB is rejected
- [ ] A stalled TCP connection hits the 30-second idle timeout
- [ ] A file offer older than 10 minutes outside the 2-minute skew allowance is rejected

## Tracker recovery:
- [ ] A tracker reboot empties the registry and lookups return `found: false`
- [ ] `tracker-reset` is relayed by a supernode to its subnet
- [ ] A relayed `tracker-reset` is byte-identical and its signature still verifies
- [ ] Devices wait 0-2 seconds of random jitter before re-registering after a reset
- [ ] Devices re-register and lookups recover after the reset
- [ ] The tracker serves lookups during a full registry after evicting a non-supernode row
- [ ] `registry-full` with reason `arena-full` is returned only when no row can be evicted; `subnet-limit` is returned for a 65th subnet
- [ ] A supernode row is never evicted to make space for a normal node


# Android
---

## Packets:
- [ ] Test if android allows receiving multicast/broadcast
	- [ ] in foreground
	- [ ] in background

## Permissions:
- [ ] Non-root permissions:
    - [ ] Receiving/sending packets (multicast/broadcast)
    - [ ] Staying in foreground/background
    - [ ] `FOREGROUND_SERVICE_REMOTE_MESSAGING`
    - [ ] `POST_NOTIFICATIONS` on Android 13+

## Service:
- [ ] `onTimeout()` closes sockets and posts a notification instead of crashing
- [ ] The Kotlin `EventChannel` delivers packets while the UI engine is detached
- [ ] The 512-packet native queue drops the oldest group message under load
- [ ] ISAR opens with the `isar_community` 3.3.x fork on a 16 KB page-size device
- [ ] No heartbeat or presence-probe timer is scheduled; the only periodic timer is the supernode inventory
- [ ] A prefix or link-property change from `ConnectivityManager` triggers re-registration with the new subnet
- [ ] File and avatar payload bytes never cross the platform channel; only headers, progress, and completion do
- [ ] A bulk header not answered by Dart within 5 seconds closes the TCP connection
- [ ] A `history-response` up to 1 MB is forwarded to Dart as one event


# ESP-32
---

## Hardware:
- [x] Test if hardware is capable of TCP/UDP:
  UDP ONLY, TCP IS TOO HIGH LOAD
- [ ] What amount of load can it handle:
  Not yet measured; see `build/todo.md`, Phase 9.
- [x] Test if battery is long enough to not die on high traffic:
  Uses less than 1 W during normal operation; lasts a couple of days on a 10,000 mAh power bank, but a USB port is preferred.

## Time:
- [ ] All ages use `esp_timer` monotonic milliseconds
- [ ] No RTC or NTP is required
- [ ] No tracker packet exposes a Unix timestamp

## Storage:
- [ ] The registry arena is allocated from free heap at boot
- [ ] `registry_capacity` and `registry_used` match the arena
- [ ] A full arena evicts a non-supernode row before returning `registry-full`
- [ ] No runtime flash write for protocol state occurs after boot (instrument the write path)
- [ ] A tracker reboot loses the registry by design and recovers through `tracker-reset`
- [ ] Offline DM storage is deferred and is not implemented

## CPU and network:
- [ ] `supernode-update` chunks are signed once and paced at 50 ms
- [ ] The receive handler never sleeps
- [ ] The 512-slot rate limiter runs before JSON parsing and signature verification
- [ ] A malformed flood does not reach the Ed25519 verifier
- [ ] A datagram over 1200 bytes is rejected before JSON parsing and signature verification
- [ ] A JSON token array over the fixed pool is rejected before signature verification
- [ ] The receive path makes no heap allocation; the parser uses a static arena
- [ ] Update, inventory, NACK, and map arrays are rejected above 5, 10, 20, and 64 entries
- [ ] WPA2-Enterprise builds with `esp_eap_client.h`
- [ ] Wi-Fi loss and reconnect do not mass-expire rows

# Desktop Python (src/)
---

Automated with `PYTHONPATH=src python -m unittest discover -s src/tests -t src` (52 tests, 2026-12-14).

## Envelope, crypto, and limits:
- [x] Canonical JSON sorts keys recursively, escapes only the required characters, and rejects floats and duplicate keys (`tests/test_canonical.py`)
- [x] Ed25519 signatures verify and a changed field fails verification
- [x] X25519 + HKDF-SHA256 derive the same DM key on both sides
- [x] XChaCha20-Poly1305 accepts a 24-byte nonce and rejects a 12-byte nonce
- [x] Tampered ciphertext and changed AAD are rejected
- [x] The DM AAD string is `message_id | public_id | target_id | timestamp_ms`
- [x] A 350-byte group message with a 32-byte display name serializes to at most 800 bytes
- [x] A group message whose JSON escaping exceeds 800 bytes is rejected by the sender
- [x] C0/C1 control characters in a display name are rejected
- [x] An oversized datagram is refused instead of fragmented

## Replay, identity, and persistence:
- [x] `seq` starts at 1 and the next value is persisted before send
- [x] A duplicate `seq` is dropped
- [x] An out-of-order `seq` inside the 64-packet window is accepted once
- [x] A `seq` older than the window is dropped
- [x] A duplicate message ID is dropped by the seen window
- [x] The oldest seen-message ID is evicted at capacity
- [x] An identity survives a restart and a zero `seq` record is rejected
- [x] Messages and replay hints survive a store restart

## Client and tracker:
- [x] A `vlan` message built by one client is accepted and stored by another client on the same subnet
- [x] A duplicate datagram is dropped
- [x] A datagram from outside the local subnet is dropped
- [x] A datagram with a bad signature is dropped
- [x] The first device in a subnet is assigned `supernode`; a second device is assigned `user`
- [x] An identical `connection-confirm` retry returns the cached `connection-response`
- [x] A different `connection-confirm` cannot reuse a consumed challenge
- [x] A `connection-confirm` with `seq <= last_seq` is rejected
- [x] A lookup returns the registered address and a miss returns `found: false`
- [x] Prefix lengths below 8 or above 30, host bits, an outside source, loopback, and link-local claims are rejected

## Live smoke test:
- [x] A desktop client registered over UDP with a local tracker on the active interface, received `role: supernode`, and sent a signed `vlan` message (2026-12-14)

# Flutter (app/)
---

Automated with `flutter analyze lib`, `flutter test`, and `flutter build linux --debug` on 2026-12-20.

## Static and unit checks:
- [x] `flutter analyze lib` reports no issues
- [x] Dart canonical JSON sorts keys recursively and emits lowercase unicode control escapes
- [x] Dart canonical JSON rejects floats and duplicate keys
- [x] A signed Linux debug bundle builds successfully

## Pending device checks:
- [ ] An Android debug APK builds with the declared permissions
- [ ] Two Flutter clients register, chat, exchange DMs, and transfer a file on a LAN
- [ ] A tracker reset causes a Flutter client to re-register once
