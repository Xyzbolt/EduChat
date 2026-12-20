# EduChat

![Python](https://img.shields.io/badge/Python-181717?style=flat-square&logo=python&logoColor=white)
![Dart](https://img.shields.io/badge/Dart-0175C2?style=flat-square&logo=dart&logoColor=white)
![Flutter](https://img.shields.io/badge/Flutter-02569B?style=flat-square&logo=flutter&logoColor=white)
![C++](https://img.shields.io/badge/C%2B%2B-181717?style=flat-square&logo=cplusplus&logoColor=white)
![ESP32](https://img.shields.io/badge/ESP32-181717?style=flat-square&logo=espressif&logoColor=white)

LAN chat and file sharing with no central server. Devices register with a tracker, learn each other's addresses, and send UDP/TCP packets directly. The tracker is RAM-only and keeps no chat history.

## Prototypes

### Desktop Python client (`src/educhat`)

Terminal UI built with `rich` and `asyncio`. Implements registration, VLAN/university chat, supernode relay, tracker reset, DMs, file transfer over TCP 5002, history catch-up, and inventory/NACK recovery.

Run:
```
cd /home/xyzbolt/Code/EduChat
pip install -r requirements.txt
PYTHONPATH=src python -m educhat --tracker 10.7.42.9:5000 --tracker-key-file tracker.key
```

Options:
- `--data-dir` application state directory
- `--tracker` tracker address as `ip:port`
- `--tracker-key` or `--tracker-key-file` base64 Ed25519 tracker public key
- `--port` local UDP port (default 5001)
- `--tcp-port` local TCP bulk port (default 5002)

Run the test suite:
```
PYTHONPATH=src python -m unittest discover -s src/tests -t src
```

### Legacy scripts prototype (`scripts/`)

Simpler UDP node/supernode/tracker scripts used for early VLAN and unicast testing.

Run:
```
cd scripts
python educhat_tracker.py      # tracker on UDP 5000
python educhat_device.py       # example device joining the tracker
```

Network test helpers under `scripts/tests/`:
```
python scripts/tests/unicast/udp_sender.py    # send to a target IP:port
python scripts/tests/unicast/udp_reciever.py   # listen on a port
python scripts/tests/multicast/sender.py       # send multicast
python scripts/tests/multicast/reciever.py     # receive multicast
```

### Flutter app (`app/`)

Terminal-like Flutter UI inspired by `~/.config/aether/theme/colors.toml`. Supports signup, tracker lookup, presence probe, DMs, file offers, and the group chat channels.

Run:
```
cd app
flutter pub get
flutter run -d linux
```

Checks and builds:
```
flutter analyze lib
flutter test
flutter build linux --debug
flutter build apk --debug
```

### ESP32 tracker firmware (`firmware/tracker`)

RAM-only ESP32 tracker. Registers devices, assigns one supernode per subnet, answers lookups, runs on-demand elections, broadcasts `tracker-reset` on boot, and paces signed `supernode-update` chunks.

Build with PlatformIO:
```
cd firmware/tracker
pio run -e esp32dev -t upload
```

Provision through environment variables or a PlatformIO `.env`:
```
WIFI_SSID=...
WIFI_PASSWORD=...
WIFI_EAP_IDENTITY=
WIFI_EAP_USERNAME=
WIFI_EAP_PASSWORD=
TRACKER_SIGNING_PRIVATE_KEY_B64=<base64 32-byte Ed25519 private key>
```

The tracker public key must match the key pinned in every client.

## Ports

| Port | Protocol | Use |
|------|----------|-----|
| 5000 | UDP | Tracker |
| 5001 | UDP | Chat / group messages |
| 5002 | TCP | File transfer and history |

## Limits

| Item | Limit |
|------|-------|
| UDP datagram | 1200 bytes |
| Group text | 350 UTF-8 bytes |
| Serialized group message | 800 bytes |
| DM text | 384 UTF-8 bytes |
| File transfer | 200 MB |

## Specs

`build/` holds the canonical design documents:
- `packets.md` — wire contract and packet types
- `client.md` — node and supernode behavior
- `tracker.md` — ESP32 tracker behavior
- `todo.md` — phased implementation checklist
- `Tests.md` — verified behavior and how to reproduce each item

`scripts/desktop_frontend/` is intentionally left untouched.