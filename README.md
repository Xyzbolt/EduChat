# EduChat

![Python](https://img.shields.io/badge/Python-181717?style=flat-square&logo=python&logoColor=white)
![Dart](https://img.shields.io/badge/Dart-0175C2?style=flat-square&logo=dart&logoColor=white)
![Flutter](https://img.shields.io/badge/Flutter-02569B?style=flat-square&logo=flutter&logoColor=white)
![C++](https://img.shields.io/badge/C%2B%2B-181717?style=flat-square&logo=cplusplus&logoColor=white)
![ESP32](https://img.shields.io/badge/ESP32-181717?style=flat-square&logo=espressif&logoColor=white)

LAN chat and file sharing with no central server. Devices register with a tracker, learn each other's addresses, and communicate directly over UDP/TCP. The tracker is RAM-only and keeps no chat history.

## Features

- VLAN and university group chat
- Direct messages with online presence check
- File transfer over TCP (up to 200 MB)
- Signed packets (Ed25519) and encrypted DM payloads (X25519 + XChaCha20-Poly1305)
- Tracker registration, lookup, supernode relay, and recovery flow
- Terminal Python client, Flutter app, and ESP32 tracker firmware

## Flutter app

<p align="center">
  <img src="docs/flutter-signup.png" alt="EduChat Flutter app" width="360" />
</p>

The Flutter client uses a terminal-style UI with tabs for VLAN, University, and DMs. Tap a username in chat to open a DM action.

## Run

Full run instructions are in [`run.md`](run.md).

### Host the tracker (Python)

The terminal client and Flutter app both need a running tracker and its public key.

```bash
cd /home/xyzbolt/Code/EduChat
pip install -r requirements.txt
PYTHONPATH=src python -m educhat.tracker --data-dir ./tracker-data --bind 0.0.0.0 --port 5000
```

The tracker prints its public key on startup:

```text
tracker running on UDP 5000
tracker public key: <base64-ed25519-public-key>
```

Keep the tracker process running. Pass that public key to clients with `--tracker-key` (or paste it into the Flutter app).

### Run the terminal client

```bash
cd /home/xyzbolt/Code/EduChat
PYTHONPATH=src python -m educhat --tracker <tracker-ip>:5000 --tracker-key "<tracker-public-key>"
```

Useful options: `--data-dir`, `--tracker-key-file`, `--port`, `--tcp-port`.

### Run the Flutter app

```bash
cd /home/xyzbolt/Code/EduChat/app
flutter pub get
flutter run -d <device-id>
```

On first launch, enter a display name, the tracker public key, and the tracker address (`ip:port`). For Android emulator, use the host-reachable address (commonly `10.0.2.2:5000` when the tracker runs on the host).

### Run the ESP32 tracker

```bash
cd /home/xyzbolt/Code/EduChat/firmware/tracker
pio run -e esp32dev -t upload
```

Set `WIFI_SSID`, `WIFI_PASSWORD`, and `TRACKER_SIGNING_PRIVATE_KEY_B64` before building. The derived public key must match the key configured in clients.

### Legacy scripts

```bash
cd /home/xyzbolt/Code/EduChat/scripts
python educhat_tracker.py
python educhat_device.py
```

The old PySide6 demo remains in `scripts/desktop_frontend/`:

```bash
cd /home/xyzbolt/Code/EduChat/scripts/desktop_frontend
pip install PySide6 psutil
python educhat_desktop.py --demo
```

## Ports

| Port | Protocol | Use |
|------|----------|-----|
| 5000 | UDP | Tracker |
| 5001 | UDP | Chat |
| 5002 | TCP | File transfer and history |

## Limits

| Item | Limit |
|------|-------|
| UDP datagram | 1200 bytes |
| Group text | 350 UTF-8 bytes |
| Serialized group message | 800 bytes |
| DM text | 384 UTF-8 bytes |
| File transfer | 200 MB |

## Project layout

- `src/educhat/` — Python tracker and terminal client
- `app/` — Flutter client
- `firmware/tracker/` — ESP32 tracker firmware
- `scripts/` — legacy prototypes and network test helpers
- `build/` — protocol/spec documents
- `Tests.md` — test notes and reproduction commands
