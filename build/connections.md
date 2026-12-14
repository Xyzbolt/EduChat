
# Outline
---
1. Intra V-Lan/subnet
2. Inter V-Lan/subnet
3. Tracker
4. Discovery
5. Presence
6. Transport Choices
7. Ports
8. Failure Modes

# Intra V-Lan/subnet
---

The university network allows broadcast and multicast inside a subnet. Both were verified on 2026-11-30 (Tests.md).

1. Group chat uses UDP broadcast to the subnet broadcast address on port 5001.
2. Every node listens on UDP port 5001, so one datagram reaches the whole subnet.
3. Multicast works and multiple nodes can send to the same group, but broadcast is the v1 choice because every device must receive the local channel anyway.
4. A node calculates its broadcast address from its active interface (IP + netmask) at startup and whenever the network changes.
5. Loopback is not needed: the sender stores its own message locally instead of sending it to itself.

# Inter V-Lan/subnet
---

Point-to-point UDP and TCP both work across VLANs (Tests.md, 2026-11-30).

1. UDP p2p is used for lookups, DM packets, presence probes, and tracker traffic.
2. TCP p2p is used for file transfer and bulk history sync.
3. Inter-VLAN multicast is untested and is treated as unavailable.
4. A group message crosses VLANs only through supernodes. A node never sends a group datagram directly to another subnet.
5. DMs do not need a supernode: once a tracker lookup (or a cached address) and a presence probe succeed, the two devices talk directly.

# Tracker
---

The tracker is an ESP32 with a static address on the university network.

1. All tracker traffic is UDP. TCP is too heavy for the ESP32 (Tests.md).
2. The tracker handles:
   1. Registration (`connection-request` -> `connection-challenge` -> `connection-confirm` -> `connection-response`)
   2. Lookup (`lookup-request` / `lookup-response`)
   3. Supernode assignment and health checks (`supernode-check`, `supernode-probe`, `supernode-offer`, `supernode-update`)
   4. Discovery replies (`TRACKER_IS`)
   5. Boot reset (`tracker-reset`)
3. The tracker never carries chat messages, files, or history.
4. The tracker's IP is the only address the app needs to know in advance.
5. The registry is RAM-only. The tracker performs no runtime flash writes for protocol state. A reboot empties the registry and triggers `tracker-reset`.

# Discovery
---

**Step 1 (Local Shout):** The app broadcasts a UDP packet to its subnet: `WHO_IS_TRACKER?` on UDP 5000 and 5001.

**Step 2 (Instant Local Reply):** Any node that has recently verified a tracker address replies `TRACKER_IS <ip>`. A normal node or supernode can answer; no tracker involvement is needed for the reply.

**Step 3 (Candidates):** The app collects replies for 2 seconds. A text reply is only a hint and is never trusted on its own.

**Step 4 (Verify):** The app sends `connection-request` to each candidate. The first valid `connection-challenge` from the pinned tracker key with the matching `request_nonce` wins. An attacker who races a fake `TRACKER_IS` cannot produce that signature.

**Step 5 (Fallback):** If nobody replies, or no candidate produces a valid signed challenge, the app tries the last-known tracker address saved on the device. The optional GitHub Gist fallback from research.md is only used when internet is available.

**Step 6 (Register):** The app completes the challenge/confirm exchange. A lost packet is retried every second for up to 10 seconds. UDP can lose packets, so a missing response is retried, not treated as a failure.

Discovery is per-VLAN. A node on a different VLAN cannot hear the shout or the `TRACKER_IS` replies; it needs a cached tracker address or the optional Gist fallback, then uses unicast, which works across VLANs. `tracker-reset` has the same limit: it is broadcast only on the tracker's VLAN and reaches other VLANs only through a supernode that heard it and forwarded the unchanged packet.

# Presence
---

There is no heartbeat, no periodic ping, and no presence sweep.

1. A device registers on app start or resume, on an IP or subnet change, after discovering a new tracker, when `tracker_boot_id` changes, and after a tracker request fails.
2. `lookup-response.last_contact_age_ms` is a hint from the tracker's monotonic uptime, refreshed by authenticated tracker requests. It is not an online flag.
3. To start a DM, the sender looks up the peer, falls back to the cached address when the lookup misses, sends `presence-request` directly, and waits 2 seconds for `presence-response`.
4. A response proves the peer is reachable now. The sender updates the peer's cached address to the source address of the response, because the lookup address may be stale. No response means `unavailable`; nothing is queued.
5. During an active DM, messages are sent directly and `dm-ack` confirms delivery. A missing ack does not trigger a heartbeat.
6. A supernode proves liveness by answering `supernode-probe`. A missing `relay-ack` or two failed history syncs triggers `supernode-check`.
7. When a node changes subnets (Wi-Fi roam or reconnect), it sends a new `connection-request` for the new subnet.

# Transport Choices
---

| Traffic | Path | Protocol | Port |
|---|---|---|---|
| Group message, local | Node -> subnet broadcast | UDP | 5001 |
| Group message, university | Node -> supernode -> supernodes -> subnet broadcast | UDP | 5001 |
| Tracker registration, lookup, health check | Node <-> tracker | UDP | 5000 |
| Presence probe | Node <-> node | UDP | 5001 |
| DM request, response, message, ack | Node <-> node | UDP | 5001 |
| Relay ack | Supernode -> node or supernode | UDP | 5001 |
| File offer, accept, decline | Node <-> node | UDP | 5001 |
| File bytes | Node <-> node | TCP | 5002 |
| History catch-up | Supernode <-> node | TCP | 5002 |
| Avatar transfer | Node <-> node | TCP | 5002 |

Rules:

1. Keep every UDP datagram under 1200 bytes to avoid IP fragmentation.
2. Group message text is capped at 350 UTF-8 bytes and the serialized message at 800 bytes. DM text is capped at 384 bytes. Longer text is rejected by the UI, not chunked.
3. Bulk data uses one TCP connection per transfer and closes it when done.
4. Never send TCP to the tracker.

# Ports
---

| Port | Protocol | Used by | Purpose |
|---|---|---|---|
| 5000 | UDP | Tracker | Registration, lookup, health checks, discovery |
| 5001 | UDP | Nodes and supernodes | Chat, DMs, presence, relay acks, discovery replies |
| 5002 | TCP | Nodes and supernodes | File bytes, history sync, avatar transfer |

Every node binds UDP 5001 for its whole lifetime. Tracker traffic must originate from that same socket so the source port is always 5001. TCP 5002 is bound only while the app is running and accepting transfers.

# Failure Modes
---

1. **Tracker IP changes:** discovery broadcast finds the new address on the tracker's own VLAN; other VLANs rely on the cached address or the optional Gist fallback. If both fail, the app is offline and retries with backoff (2s, 4s, 8s, capped at 30s).
2. **Tracker reboots:** the RAM registry is empty and `tracker_boot_id` changes. The tracker broadcasts `tracker-reset` on its own VLAN; supernodes that hear it relay the unchanged packet. Devices re-register after a random 0-2 second jitter. A device that misses it re-registers on its next tracker interaction. Until then, lookups for it return `found: false`. A VLAN whose supernode missed the reset waits for its next tracker request.
3. **Supernode goes offline:** detection is on demand. A missing `relay-ack` or two failed history syncs triggers `supernode-check`. The tracker probes for 2 seconds, then offers the role to the next candidate by `first_seq`. It sends `supernode-update` to all supernodes, recently contacted devices in the subnet, and the requester.
4. **Supernode history loss:** history held only by the dead supernode is lost. Other nodes still have their own last 200 messages; recovery from peers is future work.
5. **UDP loss:** messages carry IDs and `seq`; duplicates and replays are dropped. Group chat is best-effort; relay acks and inventory/NACK fill gaps. DMs use direct acks.
6. **Duplicate delivery:** every sender sequence and message ID is checked before processing; duplicates are dropped silently.
7. **Registry full:** the tracker evicts the least-recently-contacted non-supernode row. If no row can be evicted, it returns `registry-full`, reason `arena-full`, and the client retries with backoff. A 65th subnet is rejected with `registry-full`, reason `subnet-limit`.
8. **Split subnet:** if broadcast is blocked, local chat and discovery fail while p2p still works. The app reports "no local network" instead of pretending to be connected.
9. **Android background kill:** sockets die when the OS kills the process. The app reconnects on resume; reliability in the background is still a Working Limitation.
10. **Clock skew:** timestamps are not used for security, so an unsynchronized clock only affects displayed times, history ordering, and file-offer expiry, not replay protection.
11. **Multi-VLAN discovery and reset:** broadcast does not cross VLANs. A node without a cached tracker address cannot discover the tracker from another VLAN, and a reset propagates only through supernodes that heard it. This is a known v1 limitation, not a registration error.
