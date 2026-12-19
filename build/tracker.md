
# Outline
---
1. Roles
   1. Connector
   2. Bootstrap
   3. Supernode Selector
2. Registry
3. Presence
4. Protocol
5. Security
6. Known Limitations (v1)
7. Hardware Constraints
8. Failure and Recovery


# Roles
---

## Connector:

1. Listens on UDP port 5000 for every tracker packet.
2. Accepts `connection-request`, `connection-confirm`, `lookup-request`, `supernode-check`, `supernode-probe-response`, `supernode-accept`, and `map-request`.
3. Maintains the device registry and the supernode map.
4. Answers a `lookup-request` with the target's address, subnet, supernode flag, and last-contact age.
5. Runs the on-demand supernode health check and election.
6. Sends `supernode-update` when a subnet's supernode changes.

## Bootstrap:

1. Owns the only well-known address on the network. The app ships with the last-known address and can discover the tracker by subnet broadcast.
2. Answers `WHO_IS_TRACKER?` broadcasts with `TRACKER_IS <ip>`.
3. Challenges and confirms registration, then hands out the local supernode in `connection-response`. A supernode also receives the full map in `supernode-update` chunks.
4. Broadcasts `tracker-reset` at boot so devices re-register.
5. Does not relay, cache, or store chat messages. The tracker is a registry, not a server.

## Supernode Selector:

1. Picks exactly one supernode per subnet.
2. The first device to register in an empty subnet becomes that subnet's supernode.
3. When a supernode fails an on-demand probe, the tracker promotes the next candidate by `first_seq`, then lexicographically smallest `signing_key`.
4. If no candidate accepts, the subnet mapping is removed and the reason is `subnet-empty`.
5. Every selection or replacement increments `map_epoch` and is sent to all supernodes, recently contacted devices in the affected subnet, and the requester.

# Registry
---

The registry is a RAM-only open-addressing hash table. It is allocated once at boot from a fixed arena and is never written to flash. A tracker reboot loses the table by design; recovery is described under Failure and Recovery.

| Field | Size | Meaning |
|---|---|---|
| `signing_key` | 32 B | Ed25519 public key; the public ID |
| `encryption_key` | 32 B | X25519 public key for DMs |
| `ipv4` | 4 B | Source address of the last accepted registration |
| `port` | 2 B | Source port, must be 5001 |
| `subnet` | 4 B | Network address, verified against the source |
| `prefix` | 1 B | Prefix length, 8-30 |
| `is_supernode` | 1 B | Flag |
| `first_seq` | 4 B | Election order in the current boot |
| `last_seq` | 4 B | Highest accepted registration `seq` |
| `last_contact_ms` | 8 B | Monotonic `esp_timer` uptime in milliseconds |

Packed size: 92 bytes.

Rules:

1. Key the table by `signing_key`. A repeated registration updates the existing row.
2. There is no fixed device cap. At boot the firmware reserves `REGISTRY_ARENA_BYTES` from free heap, currently 64 KiB, which gives roughly 712 rows at 92 bytes. The resulting `registry_capacity` and `registry_used` are reported in `connection-response` and `registry-full`. A smaller arena is allowed; the protocol has no 500-device constant. Open addressing probes at most `registry_capacity` slots before reporting a miss; eviction uses backward-shift deletion or a tombstone so probe chains stay valid.
3. The tracker never reports or stores a client-supplied address. It uses the source address from the UDP packet and requires the source port to be 5001, the same socket the device uses for peer traffic.
4. The source address must belong to `subnet/prefix`. Prefixes outside 8-30 are rejected, as are host bits set in `subnet`, `0.0.0.0/8`, loopback, link-local, multicast, and reserved ranges.
5. The registry is bounded by the arena, not by time. Under arena pressure the tracker evicts the least-recently-contacted non-supernode row first. If every row is a supernode and the arena is full, it returns `registry-full` with reason `arena-full` and `retry_after_ms`. Stale rows remain until pressure removes them; a lookup may return an address for a device that has gone offline, and the presence probe decides.
6. The tracker's own address is not stored in the registry.
7. The supernode map is `subnet -> (public_id, ip, port)` and is derived from the registry flags. It holds at most 64 subnets; a registration for a 65th subnet is rejected with `registry-full`, reason `subnet-limit`.
8. `first_seq` is assigned from a boot-local counter when a device first registers. It is not a wall-clock value. `last_seq` is used to reject replayed registrations.
9. All ages are monotonic. There is no NTP, no RTC, and no `tracker_time` field.
10. An empty slot has `signing_key` all zero; no valid Ed25519 public key is all zero. Deletion uses backward-shift deletion, so there are no tombstones and no separate per-slot state byte. The 64 KiB arena holds only the 92-byte rows; table metadata such as capacity and used count is separate and small.

# Presence
---

There is no heartbeat, no periodic registration, and no presence sweep.

1. A device registers on app start or resume, on an IP or subnet change, after discovering a new tracker, when `tracker_boot_id` changes, or when a tracker request fails.
2. `last_contact_ms` is updated by an accepted registration and by any later authenticated `lookup-request`, `supernode-check`, or `map-request` from a row that already exists. It is not updated by unsigned discovery.
3. `lookup-response` returns `last_contact_age_ms` as a hint. It is not an online flag and never gates a lookup.
4. A device that wants to DM a peer sends `presence-request` directly and waits 2 seconds for `presence-response`. A response is the only proof that the peer is reachable now.
5. A device that stops responding remains in the registry until arena pressure removes it. Lookups for it still return the last address, and the probe fails.
6. When the tracker's Wi-Fi link drops, no new contacts arrive, but ages keep counting on the monotonic clock. No presence sweep runs and no rows are expired by time. On reconnect the tracker resumes accepting registrations; clients re-register on their next network event or failed request. Nothing is mass-expired.
7. A tracker boot resets all ages because the registry is empty. Devices re-register after `tracker-reset` or on their next tracker interaction.

# Protocol
---

All packets are UDP and are defined in packets.md.

1. Registration
   1. `connection-request` carries the public ID, a `request_nonce`, `seq`, and a signature.
   2. `connection-challenge` binds a random 16-byte challenge to the source IP, `request_nonce`, and `public_id` for 10 seconds. When all 64 slots are live, the oldest entry, used or unused, is replaced. An evicted challenge can no longer be retried.
   3. `connection-confirm` carries the challenge, encryption key, subnet, prefix, and listen port. The tracker verifies the signature, the challenge and its bound `public_id`, `seq > last_seq` (or an idempotent equal retry from the same source), and the source address.
   4. `connection-response` returns role, subnet, local supernode, `map_epoch`, `tracker_boot_id`, `registry_capacity`, and `registry_used`.
   5. A supernode receives the full map in chunked `supernode-update` packets with reason `initial` immediately after registration.
   6. Retries use a fresh challenge and a higher `seq`. A client that only lost the response may resend the identical `connection-confirm` once; the tracker returns the cached `connection-response`. A different confirm with an already-used challenge is rejected.
   7. A device keeps its role while its subnet is unchanged; a new subnet is treated as a fresh registration and may trigger an election for the old subnet.
2. Lookup
   1. `lookup-request` carries `target_id` and `request_nonce`.
   2. `lookup-response` returns `found`, `target_id`, encryption key, address, subnet, `is_supernode`, `last_contact_age_ms`, `map_epoch`, and the requester's `local_supernode`.
   3. Unknown target: `found: false`; the tracker does not guess.
3. Supernode selection
   1. A first registration in an empty subnet is assigned `supernode` immediately; the response names the device itself as `local_supernode`. While an election is in progress for that subnet, a new registration is assigned `user` and does not auto-promote.
   2. On a `supernode-check`, the tracker verifies that `supernode_id` is the current supernode for the requester's subnet; otherwise it drops the check. Only one probe or election per subnet runs at a time. A second check for the same subnet is coalesced into the active probe and receives the same `alive` result. While `election_in_progress` is set, a check returns `alive: false` and `local_supernode: null` immediately without starting another election. The tracker sends `supernode-probe` to the registered address and waits 2 seconds for `supernode-probe-response`. It accepts only a response whose `public_id` equals `supernode_id` and echoes the nonce.
   3. If the probe answers, the tracker returns `supernode-check-response` with `alive: true` and the current map epoch to every coalesced requester.
   4. If the probe fails, the tracker sets `election_in_progress`, clears the role, increments `map_epoch`, and sends every waiting requester a `supernode-check-response` with `alive: false` and `local_supernode: null` before starting the offer loop. A requester does not wait for the election result in this response.
   5. The tracker offers the role to candidates in `first_seq` order, breaking ties by smallest `signing_key`. The failed supernode is excluded from this election. Each candidate has 2 seconds to send `supernode-accept`; at most five candidates are tried. The tracker accepts only the offered candidate's `public_id` from that candidate's registered address during the 2-second window, and clears the offer on accept or timeout.
   6. On acceptance, the tracker sets the flag, clears `election_in_progress` and the offer, and sends `supernode-update` with reason `elected` to all supernodes, to recently contacted devices in the subnet, and to the requester.
   7. If no candidate accepts, the tracker removes the subnet entry, clears `election_in_progress`, and sends `supernode-update` with reason `subnet-empty`.
4. Map updates
   1. `supernode-update` is pushed to all supernodes, to devices in the affected subnet whose `last_contact_age_ms` is at most 10 minutes, and to the requester.
   2. Chunks carry at most 5 entries, are signed once, and are paced through a FreeRTOS TX queue 50 ms apart.
   3. `reason` is `initial`, `elected`, `subnet-empty`, or `map-request`.
   4. A supernode with an old or incomplete map sends `map-request`; the tracker resends the full map with the requester's nonce. A full-map push goes only to supernodes; a normal node receives only its own subnet entry.
5. Discovery
   1. Receive `WHO_IS_TRACKER?` on UDP 5000 and reply `TRACKER_IS <ip>` directly to the sender. Do not broadcast the reply.
   2. The text reply is only a hint. Clients accept a tracker only after a signed `connection-challenge` verifies against the pinned key.
6. Tracker reset
   1. At boot the tracker picks a random `tracker_boot_id` and broadcasts the signed `tracker-reset` packet three times, 200 ms apart, on UDP 5000 and 5001. The packet is unchanged on relay.
   2. A supernode that receives it from the tracker address verifies the signature, rebroadcasts the unchanged packet once locally, and forwards it once to every peer supernode. A supernode that receives it from a peer rebroadcasts it locally only. Re-signing or rewriting is invalid.
   3. Devices deduplicate by `tracker_boot_id`, wait a random 0-2 seconds, then start registration.

# Security
---

1. Registration
   1. `connection-request` and `connection-confirm` carry a signature over the canonical payload.
   2. The tracker verifies the signature before inserting or updating a row.
   3. The challenge is single-use, bound to the source IP, `request_nonce`, and `public_id`, and expires after 10 seconds. A used challenge is retained until expiry with its cached response so an identical retry is idempotent; any different confirm is rejected. This blocks replay across tracker reboots, where `last_seq` is lost.
   4. The tracker verifies `subnet/prefix` against the source address and rejects host bits, prefix lengths outside 8-30, `0.0.0.0/8`, loopback, link-local, multicast, and reserved ranges.
   5. A `connection-confirm` with `seq < last_seq` is rejected. A `connection-confirm` with `seq == last_seq` from the same source and inside the challenge lifetime is accepted only when it is identical to the confirm that consumed the challenge; the tracker returns the cached response without changing the row.
   6. Treat more than one change of claimed `subnet/prefix` from the same source within 10 seconds as abuse and reject the registration.
2. Requests
   1. Verify the signature on every `lookup-request`, `supernode-check`, `map-request`, and `supernode-accept` before acting or refreshing `last_contact_ms`.
   2. A lookup from a device with no row is answered but never creates or refreshes a row.
   3. Accept a `supernode-check` only from a registered device in the suspect's subnet, and only when `supernode_id` matches that subnet's current supernode.
   4. Accept at most one `supernode-check` per source per 10 seconds; drop additional checks silently.
   5. Serve a `map-request` only to a registered supernode.
   6. Serve at most one `map-request` per supernode per 10 seconds.
3. Tracker authenticity
   1. The tracker has its own Ed25519 keypair.
   2. The public key is pinned in the app at build time.
   3. Every JSON tracker packet is signed; clients reject unsigned or wrong-key JSON packets.
   4. Key rotation requires a new app build. This is a documented limitation.
4. Privacy
   1. The tracker sees public keys, IP addresses, ports, subnets, and timing. It does not see message content.
   2. Do not add usernames, bios, avatars, or message previews to the registry.
5. Abuse
   1. Rate-limit each source IP to 5 packets per second in a fixed-size 512-slot table. Never allocate per source address.
   2. Run cheap checks first: rate limit, packet size, JSON parse, source subnet, then Ed25519 verify. A malformed flood must not reach the signature verifier.
   3. Drop malformed JSON silently.
   4. A compromised tracker can deny service or return wrong addresses, but cannot decrypt DMs or forge signed messages.
   5. A replayed registration is blocked by the challenge and by `last_seq`. A replayed lookup can only refresh the sender's last-contact age; it cannot change addresses or roles.
6. Reset
   1. There is no authentication for a factory reset. Physical access to the device is trusted.

# Known Limitations (v1)
---

1. Subnet prefix spoofing
   1. The tracker checks that the source address falls inside the claimed `subnet/prefix`, but it cannot attest the real on-link prefix.
   2. A malicious registered device can claim a wider prefix, down to /8, create a bogus map entry, and attract or disrupt relay traffic for that range. Clients trust the tracker map as authoritative.
   3. There is no router or prefix attestation in v1. A future version can require signed prefix claims from the network.
2. Supernode map exhaustion
   1. The map holds at most 64 distinct subnet keys. A 65th subnet is rejected with `registry-full`, reason `subnet-limit`.
   2. Sixty-four registrations from distinct claimed prefixes fill the map. Supernode rows are never evicted, so an attacker who becomes supernode in all 64 subnets can pin the map until a tracker reboot.
   3. There is no per-subnet quota, subnet eviction, or reputation system in v1. Operators must restart the tracker or remove the offending devices physically.
3. Multi-VLAN discovery and reset
   1. Discovery broadcasts and the tracker's `tracker-reset` broadcast are not routed between VLANs. A node that cannot hear the tracker's VLAN needs the cached tracker address or the optional Gist fallback.
   2. A reset reaches another VLAN only when a supernode that heard it forwards the unchanged packet over unicast to peer supernodes in its cached map, and those supernodes rebroadcast locally.
   3. A node whose local supernode missed the reset learns the new `tracker_boot_id` only on its next successful tracker request or failed lookup. Until then, it may keep a stale `local_supernode`.
4. Tracker key rotation requires a new app build. The pinned key is compiled in.

# Hardware Constraints
---

1. UDP only. Do not open a TCP listener; the ESP32 cannot handle the connection load (Tests.md).
2. RAM budget
   1. The registry arena is 64 KiB by default, about 712 rows. It is allocated once at boot; no per-packet allocation. Measure free heap before raising it.
   2. The supernode map is at most 64 entries.
   3. Packet buffers are fixed-size. The receive loop never allocates.
3. No runtime flash writes
   1. The registry, supernode map, challenges, rate-limit table, and counters are RAM-only.
   2. The application performs no runtime flash writes for protocol state after boot. Wi-Fi credentials and firmware are provisioned at build/flash time.
   3. A tracker reboot intentionally loses the registry; `tracker-reset` and on-demand registration rebuild it.
4. No wall clock
   1. All ages use `esp_timer` monotonic milliseconds. There is no NTP dependency and no RTC.
   2. Never expose a Unix timestamp from the tracker.
5. CPU
   1. The receive loop must never block. One pass per packet, no sleeps inside the handler.
   2. Sign each broadcast once, not once per recipient. Queue unicast sends through a paced FreeRTOS TX task.
   3. There is no presence sweep task and no periodic registry walk.
6. Crypto and JSON
   1. Use one preallocated mbedTLS Ed25519 verification context and one signing context. Do not allocate a context per packet.
   2. The tracker signing key is provisioned at flash time, read once at boot, and never written back. Key generation on the device is not part of v1.
   3. Parse JSON with a fixed token pool sized for the largest valid datagram, or a parser with a static arena. Never use `String`, `new`, or `malloc` in the receive path.
   4. Reject a datagram over 1200 bytes before JSON parsing and signature verification. Reject a token array larger than the pool.
   5. Cap decoded arrays at the protocol maxima: 5 update entries per chunk, 10 inventory IDs, 20 NACK IDs, 64 subnets in an assembled map.
   6. The rate limiter runs first, then size check, JSON parse, and Ed25519 verify. A malformed or over-cap packet must never reach the verifier.
7. Network
   1. WPA2-Enterprise via `esp_eap_client.h` (the `esp_wpa2.h` API is deprecated in ESP-IDF 5.1+ and Arduino-ESP32 3.x).
   2. Reconnect automatically if the Wi-Fi link drops. On reconnect, resume accepting registrations; do not expire rows.
8. Power
   1. Runs from a USB port or power bank; measured under 1 W in normal operation (Tests.md).

# Failure and Recovery
---

1. Tracker reboot
   1. The registry and map are empty. `tracker_boot_id` changes and `map_epoch` restarts at 1.
   2. The tracker broadcasts `tracker-reset` three times on its subnet. Supernodes that hear it relay the unchanged packet to their subnet and to peer supernodes in their cached map. Devices re-register after a random 0-2 second jitter.
   3. A node that never hears the reset learns the new `tracker_boot_id` on its next tracker request and re-registers then. Multi-VLAN relay is best-effort; see Known Limitations.
   4. The first device in each subnet becomes its supernode again; a different device may win if it registers first.
   5. A device that misses the reset re-registers on its next lookup, history failure, or app resume. Until then, lookups for it return `found: false`.
   6. This is the cost of no flash and no heartbeat. It is a documented v1 limitation.
2. Tracker address change
   1. Clients discover the new address by broadcast on the tracker's VLAN and verify the pinned key. Other VLANs use the cached address or the optional Gist fallback.
   2. The last-known address fallback is updated whenever a discovery succeeds.
3. Supernode offline
   1. Detection is on demand: a missing `relay-ack` or two failed history syncs triggers `supernode-check`.
   2. The tracker probes the supernode for 2 seconds. A failure starts the candidate offer flow.
   3. The new supernode starts with an empty history. It fills from broadcasts it hears; recovery from peer nodes is future work.
4. Registry full
   1. Evict the least-recently-contacted non-supernode row. If no row can be evicted, respond with `registry-full`, reason `arena-full`, and `retry_after_ms`.
   2. The client shows "network busy" and retries with backoff.
5. Duplicate trackers
   1. Only one tracker is authoritative. Clients trust the signed challenge from the pinned key, not the first text reply.
   2. If a second tracker appears with the same pinned key, the client keeps the address that first completed registration and ignores competing discovery replies until the connection drops.
6. Wi-Fi loss
   1. No presence sweep runs and no rows are expired by time, so an outage does not mass-expire the registry.
   2. Clients re-register on reconnect or on their next failed tracker request.
   3. After a long outage, `last_contact_age_ms` grows and is only a hint; the presence probe still decides reachability.

## Implementation notes (2026-12-20)

- `firmware/tracker/tracker.ino:762` handles `supernode-check` with immediate candidate promotion. The probe/offer handshake in Protocol section 3 is not implemented in the ESP32 build yet; the RAM-only registry and signed `supernode-update` path are implemented at `firmware/tracker/tracker.ino:525`.
- `firmware/tracker/tracker.ino:886` allocates the registry from free heap at boot and reports capacity; no protocol state is written to flash.
