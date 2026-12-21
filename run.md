# Running EduChat

## Ports

- UDP 5000: tracker
- UDP 5001: chat
- TCP 5002: file transfer and history

## 1. Python tracker (desktop / lab)

The tracker stores only RAM state. It writes its signing key under the data directory on first boot and prints the public key. Use that public key in every client.

```bash
cd /home/xyzbolt/Code/EduChat
pip install -r requirements.txt
PYTHONPATH=src python -m educhat.tracker --data-dir ./tracker-data --bind 0.0.0.0 --port 5000
```

Options:
- `--bind` address to bind (default `0.0.0.0`)
- `--port` UDP port (default `5000`)
- `--data-dir` where the tracker key is stored
- `--no-announce` skip `tracker-reset` broadcasts on boot

The terminal will print:

```text
tracker running on UDP 5000
tracker public key: <base64-ed25519-public-key>
```

## 2. Python terminal client

Run one client per machine/user. Each client needs the tracker public key and (optionally) the tracker address.

```bash
cd /home/xyzbolt/Code/EduChat
pip install -r requirements.txt
PYTHONPATH=src python -m educhat --tracker <tracker-ip>:5000 --tracker-key "<tracker-public-key>"
```

Options:
- `--data-dir` local state directory (identity, store)
- `--tracker` tracker address as `ip:port`
- `--tracker-key` base64 tracker public key
- `--tracker-key-file` path to a file containing the key
- `--port` local UDP port (default `5001`)
- `--tcp-port` local TCP port (default `5002`)

Terminal commands (inside the client):
- `/help`
- `/c vlan` or `/c university`
- `/dm <public_id>`
- `/dmoff`
- `/file <path>` (while in DM mode)
- `/id`
- `/status`
- `/peers`
- `/clear`

## 3. Flutter app (Android emulator / device / Linux)

```bash
cd /home/xyzbolt/Code/EduChat/app
flutter pub get
flutter run -d <device-id>
```

Useful device commands:

```bash
flutter devices
flutter emulators
flutter emulators --launch Medium_Phone
```

When the app opens:
1. Enter a display name.
2. Paste the tracker public key printed by the Python tracker.
3. Enter the tracker address as `ip:port` (for an Android emulator, use the host machine address reachable from the emulator, commonly `10.0.2.2:5000` when the tracker runs on the host).
4. Tap `create identity`.

The app has three tabs: VLAN, University, and DMs. DMs require the peer's public ID (shown in the status dialog). The tracker address and public key can be changed later from the info panel; saving reconnects with the new tracker.

If the emulator exits with `Lost connection to device`, start the debug run with Impeller disabled:

```bash
flutter run -d <device-id> --no-enable-impeller
```

The debug APK also disables Impeller in `AndroidManifest.xml`, so installed builds use Skia. If the emulator itself still dies, launch it with software graphics and a valid SDK root:

```bash
env ANDROID_SDK_ROOT=/home/xyzbolt/Android/Sdk \
  ANDROID_AVD_HOME=/home/xyzbolt/.config/.android/avd \
  /home/xyzbolt/Android/Sdk/emulator/emulator \
  -avd Pixel_9_Pro -no-snapshot -no-boot-anim -gpu swiftshader
```

Use an AVD whose `image.sysdir.1` exists under `$ANDROID_SDK_ROOT/system-images`; the old `Medium_Phone` AVD points at a missing `android-37.1` image.

Builds/checks:

```bash
cd /home/xyzbolt/Code/EduChat/app
flutter analyze lib
flutter test
flutter build apk --debug
flutter build linux --debug
```

## 4. Legacy desktop frontend (PySide6 demo)

This is the original prototype UI under `scripts/desktop_frontend/`. It is kept separate from the main `src/educhat` client.

```bash
cd /home/xyzbolt/Code/EduChat/scripts/desktop_frontend
pip install PySide6 psutil
python educhat_desktop.py --demo
```

To run it against the legacy network implementation in the same folder:

```bash
python educhat_desktop.py <username>
```

## 5. ESP32 tracker (PlatformIO)

The ESP32 tracker is RAM-only. Configure Wi-Fi and the tracker signing key before building.

```bash
cd /home/xyzbolt/Code/EduChat/firmware/tracker
pio run -e esp32dev -t upload
```

Provisioning values (environment variables or `.env` used by PlatformIO):

```text
WIFI_SSID=...
WIFI_PASSWORD=...
WIFI_EAP_IDENTITY=
WIFI_EAP_USERNAME=
WIFI_EAP_PASSWORD=
TRACKER_SIGNING_PRIVATE_KEY_B64=<base64 32-byte Ed25519 private key>
```

Notes:
- The tracker public key derived from the signing key must match the key configured in clients.
- The ESP32 build needs the ESP32 platform/core and the listed Arduino libraries (`ArduinoJson`, `Crypto`, `micro-ecc`).

## 6. Legacy script prototype

Simple UDP scripts used during early protocol testing:

```bash
cd /home/xyzbolt/Code/EduChat/scripts
python educhat_tracker.py
python educhat_device.py
```

Manual packet test helpers:

```bash
python scripts/tests/unicast/udp_reciever.py
python scripts/tests/unicast/udp_sender.py
```
