# EduChat ESP32 Tracker

Minimal v1 tracker firmware for the EduChat LAN protocol. The tracker is a RAM-only registry and discovery service; it never stores chat messages and never writes protocol state to flash.

## Features

- UDP 5000 listener with `WHO_IS_TRACKER?` / `TRACKER_IS` discovery
- Signed `connection-request` -> `connection-challenge` -> `connection-confirm` -> `connection-response`
- 64-slot challenge table with a 10-second TTL and cached idempotent confirm responses
- RAM-only registry arena allocated from free heap; `registry_capacity` and `registry_used` are reported
- X25519 key, address, subnet, role, sequence, and last-contact tracking per device
- `lookup-request` / `lookup-response` with `last_contact_age_ms`
- First registrant per subnet becomes supernode; on-demand `supernode-check` promotes a replacement or reports `subnet-empty`
- Chunked, signed `supernode-update` packets paced 50 ms apart through a fixed TX queue
- Signed `tracker-reset` broadcast three times at boot on UDP 5000 and 5001
- WPA2-Personal or WPA2-Enterprise (`esp_eap_client`) with automatic reconnect
- Fixed 512-slot rate limiter and cheap checks before Ed25519 verification

## Build

Use PlatformIO with an ESP32 board and the Arduino framework. Provide configuration through environment variables or a PlatformIO `.env` file:

```
WIFI_SSID=...
WIFI_PASSWORD=...
WIFI_EAP_IDENTITY=
WIFI_EAP_USERNAME=
WIFI_EAP_PASSWORD=
TRACKER_SIGNING_PRIVATE_KEY_B64=<base64 32-byte Ed25519 private key>
```

Then run:

```
pio run -e esp32dev -t upload
```

The private key is provisioned at build/flash time and must match the tracker public key pinned in every client. Registry, supernode map, challenges, rate-limit slots, and TX queue are RAM-only and are lost on reboot by design.

## Notes

- Signatures use canonical JSON from `build/packets.md`; all packets are capped at 1200 bytes.
- Ages use `esp_timer` monotonic milliseconds. There is no wall clock, NTP, or RTC dependency.
- The firmware targets the protocol in `build/tracker.md` and `build/packets.md`.
