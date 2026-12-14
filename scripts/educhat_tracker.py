#this script acts as the tracker, simplified for testing the supernode and normal node code
import socket
import json

TRACKER_PORT = 5000

sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
sock.bind(('0.0.0.0', TRACKER_PORT))
sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
sock.settimeout(1.0)

connected_devices = {}   # public_id -> {"subnet", "supernode", "device_addr"}  (keyed by id so retries don't create duplicates)
supernodes = {}          # subnet -> (ip, port) of that subnet's supernode
supernode_ids = {}       # subnet -> public_id of that subnet's supernode


def main():
    print(f"Tracker listening on port {TRACKER_PORT}...")
    try:
        start_listening_for_connections()
    except KeyboardInterrupt:       # Ctrl+C anywhere in the loop (not just inside recvfrom)
        print("\nShutting down...")


def start_listening_for_connections():
    while True:
        try:
            data, node_addr = sock.recvfrom(4096)
            payload = json.loads(data.decode("utf-8"))
            print(payload)
        except socket.timeout:
            continue
        except (UnicodeDecodeError, json.JSONDecodeError):
            continue   # ignoring unrelated traffic

        if not (isinstance(payload, dict)
                and payload.get("application") == "educhat"
                and payload.get("message_type") == "connection-request"):
            continue

        subnet = payload.get("subnet")
        public_id = payload.get("public_id")
        if not subnet or not public_id:      # ignore malformed requests
            continue

        # A device becomes the supernode if its subnet has none yet, OR if it
        # already IS that subnet's supernode (UDP retry / app restart). Without
        # the second check, a retried request would demote the real supernode.
        is_supernode = subnet not in supernodes or supernode_ids[subnet] == public_id

        print(f"is this subnet a supernode: {is_supernode}")
        if is_supernode:
            supernodes[subnet] = node_addr       # refresh the address (it may have changed)
            supernode_ids[subnet] = public_id
            response = {
                "application": "educhat",
                "role": "supernode",
                "supernodes": supernodes,         # key name matches what the device code reads
            }
        else:
            response = {
                "application": "educhat",        # the device ignores replies without this
                "role": "user",                  # the device code checks for "user"
            }

        connected_devices[public_id] = {
            "subnet": subnet,
            "supernode": is_supernode,
            "device_addr": node_addr,
        }
        sock.sendto(json.dumps(response).encode("utf-8"), node_addr)
        print(f"{public_id} at {node_addr} connected as {response['role']}")


if __name__ == "__main__":
    main()
