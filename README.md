# Educhat

A university-wide chat and file-sharing platform that runs entirely over the local network. **No server, no internet connection needed.**

![Python](https://img.shields.io/badge/Python-181717?style=flat-square&logo=python&logoColor=white)
![C++](https://img.shields.io/badge/C++-181717?style=flat-square&logo=cplusplus&logoColor=white)
![ESP32](https://img.shields.io/badge/ESP32-181717?style=flat-square&logo=espressif&logoColor=white)

The design documents in [`build/`](build/) are the canonical specification. The roadmap below is the original plan; where it differs, `build/` wins.

# Outline
1. Features
2. Obstacles
3. Roadmap
4. Working Limitations
5. Reference (for future features)


# Features

- Local VLAN chat channels
- University-wide chat channel
- Online DMs with end-to-end encryption
- High-speed file transfer


# Obstacles

1. VLANs
   - p2p is allowed, even across VLANs
   - Multicasting and broadcasting are allowed inside a VLAN
   - Broadcasting on a different VLAN is not allowed
   - Cannot send too many p2p packets, or the network lags
2. Users
   - IP addresses constantly change as users reconnect
   - Cannot put too much strain (storage or compute) on users, as that drains the battery
3. Serverless
   - Cannot create persistent storage on the tracker, so chat is pseudo-ephemeral
   - The ESP32 tracker has no runtime flash writes for protocol state and no wall clock


# Roadmap

### 1. Local VLAN Chat

- Broadcast packets on UDP 5001 inside the subnet
- Everyone listens to the broadcast and can also send to it, allowing a simple chat application
- Each message has a message ID and a per-sender sequence number to avoid duplicates and replays
- Group text is capped at 350 UTF-8 bytes so a relayed packet stays under 1200 bytes

### 2. Identity and Security (Peer IDs)

- IPs change, so on first install the app creates Ed25519 signing keys and X25519 encryption keys
- The public signing key is the ID that identifies the device, regardless of IP changes
- Messages are signed with Ed25519 for identity
- DMs use X25519, HKDF-SHA256, and XChaCha20-Poly1305 with 24-byte nonces
- Timestamps are integer Unix milliseconds and are not used for security

### 3. University Wide

- Use a tracker (simple ESP32) with a static IP that keeps a RAM-only registry
- Every device registers on startup, resume, or a network change, or after a tracker reset or a failed request; there is no heartbeat
- Registration uses a signed challenge so an old registration cannot be replayed after a tracker reboot
- The tracker selects one supernode per subnet; the first device to register in an empty subnet gets the role
- Users broadcast in their VLAN. The supernode p2p-forwards to other supernodes, which broadcast to their subnets
- If a supernode stops answering, the tracker probes it on demand and offers the role to the next candidate by registration order
- A tracker reboot broadcasts `tracker-reset`; devices re-register. Until then, lookups miss, though a cached peer address plus the presence probe can still work

### 4. Pseudo-Persistence

- Each supernode stores the last 200 messages per channel
- A new device looks up its local supernode through the tracker and requests history over TCP
- There is no "New User" broadcast and no 100-message limit
- The tracker never stores messages

### 5. Recovery

- Supernodes provide a NACK-based reliability system
- Supernodes broadcast chunked inventories of message IDs, 10 IDs per packet
- Nodes check which messages they are missing and ask the supernode to resend them
- More than 20 missing messages fall back to TCP history

### 6. Direct Chat (Online Only)

- p2p is allowed on the network, even across subnets
- DMs use direct UDP between participants
- Before starting a DM, the sender performs a 2-second presence probe; no response means unavailable
- Both participants must be online. Asynchronous delivery and sender-side queues are deferred and are not part of v1
- The tracker only provides the address lookup

### 7. File Sharing

- Use direct TCP 5002 for speed
- Allow users to send files in active DMs and require the receiver to accept
- The receiver verifies the file against the accepted offer and a SHA-256 hash
- Transfers are capped at 200 MB


# Working Limitations

### Android

- Keeping the process alive: use a `remoteMessaging` foreground service, not `dataSync`
- Android 15+ calls `onTimeout()`; the service handles it
- Background broadcast reception is still unverified
- ISAR is used through the maintained `isar_community` 3.3.x fork

### ESP32

- The tracker is UDP-only; TCP is too much load
- The registry is RAM-only and has no fixed device count. Capacity is reported from the RAM arena; a reboot loses it
- The supernode map is capped at 64 subnets per tracker. Sixty-four distinct claimed subnets can fill it, and supernode rows are not evicted
- A device's `subnet/prefix` claim is checked only against its source address. The tracker cannot attest the real on-link prefix, so a wider claim can pollute the map
- No runtime flash writes for protocol state are allowed
- No RTC or NTP: all ages use monotonic uptime
- The tracker answers lookups with a last-contact age, not an online flag

### Tracker disconnection from EduRoam

- Need a way to communicate to every device on EduChat that the tracker's IP changed
- Discovery handles the local case; the last-known address is the fallback
- Discovery and `tracker-reset` broadcasts do not cross VLANs. Relay depends on a supernode that heard the reset, so some VLANs learn about a reboot only on their next tracker request
- A device that misses the reset re-registers on its next tracker interaction

### Presence

- There is no global "who is online" list
- A DM start can wait up to 2 seconds for a presence probe
- A tracker reboot temporarily returns `found: false` until devices re-register


# Reference (for future features)

### Bootstrap node and Distributed Hash Table (DHT)

- A shared hash table
- The hash table has a method of sharing between users
- Find the IP through the users (the tracker is only needed to start the setup)

### Online tracker

- Have the tracker be on Supabase/Firebase
- Everything else stays serverless
