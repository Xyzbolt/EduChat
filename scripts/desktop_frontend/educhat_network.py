"""
educhat_network.py
------------------
The network layer of the EduChat desktop app. The UI (educhat_desktop.py) only
ever talks to this class through THREE functions:

    connect_to_educhat()  -> joins EduChat, returns the tracker's reply (dict)
    send_message(text)    -> sends a chat message
    receive_message()     -> returns ONE message as a dict, or None (see below)

Everything is UDP, matching educhat_device.py / supernode.py / ordinary_node.py.
You can replace the body of this class with your own network code as long as
these three functions keep the same inputs and outputs. The UI won't notice.

Message dict returned by receive_message():
    {
        "username":        "user-111",     # who sent it (their public_id)
        "timestamp":       1733580000.0,   # unix time (seconds) when it was sent
        "message_content": "hello"
    }
"""

import json
import queue
import socket
import threading
import time
import uuid
from collections import deque

# ----------------------------------------------------------------------------
# Settings (taken from educhat_device.py)
# ----------------------------------------------------------------------------
TRACKER_ADDR = ("10.7.76.88", 5000)   # the tracker's address
LOCAL_PORT = 5001                      # port every EduChat device listens on
CONNECT_TIMEOUT = 10                   # seconds to wait for the tracker's reply


class EduChatNetwork:
    def __init__(self, public_id="user-111", tracker_addr=TRACKER_ADDR):
        self.public_id = public_id        # stays the same for life (the IP can change)
        self.tracker_addr = tracker_addr
        self.sock = None                  # the single UDP socket used for everything
        self.role = None                  # "supernode" or "user", assigned by the tracker
        self.supernodes = {}              # other supernodes (only used if we are one)
        self.broadcast_ip = None          # broadcast address of our subnet

        # Remember the ids of messages we've already handled. This stops us
        # showing the same message twice (e.g. our own message arriving both
        # directly and again via the subnet broadcast) and stops supernodes
        # from relaying a message around in circles.
        self._seen_ids = deque(maxlen=500)

    # ------------------------------------------------------------------
    # 1) CONNECT  (blocking, the UI runs this on its own thread)
    # ------------------------------------------------------------------
    def connect_to_educhat(self):
        # imported here so the UI's --demo mode doesn't need psutil installed
        from educhat_device import get_network_info   # used exactly as-is

        # Our subnet's broadcast address + network address (same as educhat_device.main)
        broadcast_ip, network_addr = get_network_info()
        self.broadcast_ip = str(broadcast_ip)    # sendto() needs a plain string

        # Create the UDP socket and allow broadcasting
        self.close()
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.sock.bind(("0.0.0.0", LOCAL_PORT))
        self.sock.settimeout(1.0)   # so recvfrom never blocks forever

        # The same payload educhat_device.connect_to_educhat sends
        request = {
            "application": "educhat",
            "public_id": self.public_id,
            "message_type": "connection-request",
            "subnet": str(network_addr),
        }
        encoded = json.dumps(request).encode()

        # UDP can lose packets, so re-send the request every second until the
        # tracker answers (or we give up after CONNECT_TIMEOUT seconds).
        deadline = time.time() + CONNECT_TIMEOUT
        while time.time() < deadline:
            self.sock.sendto(encoded, self.tracker_addr)
            try:
                data, _addr = self.sock.recvfrom(4096)
            except socket.timeout:
                continue
            try:
                payload = json.loads(data.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError):
                continue   # not for us, ignore

            # The tracker's reply contains our role (and the supernode list)
            if (isinstance(payload, dict)
                    and payload.get("application") == "educhat"
                    and "role" in payload):
                self.role = payload["role"]
                self.supernodes = payload.get("supernodes") or {}
                print(f"supernode list: {self.supernodes}")
                return payload

        self.close()
        raise ConnectionError("The EduChat tracker did not reply. "
                              "Are you on the university network?")

    # ------------------------------------------------------------------
    # 2) SEND
    # ------------------------------------------------------------------
    def send_message(self, text):
        if self.sock is None:
            raise ConnectionError("Not connected to EduChat")

        payload = {
            "application": "educhat",
            "public_id": self.public_id,
            "message_type": "communication",
            "message_id": uuid.uuid4().hex,   # unique id (used for de-duplication)
            "timestamp": time.time(),
            "message": text,
        }
        data = json.dumps(payload).encode()   # real JSON, so receivers can parse it

        # a) Send a copy to OURSELVES. This is how our own messages come back
        #    through receive_message(), exactly like everyone else's.
        self.sock.sendto(data, ("127.0.0.1", LOCAL_PORT))
        # b) Broadcast to everyone on our subnet (what ordinary_node.py does).
        #    If we're a supernode, receive_message() will relay it onward.

        #for loop is only here when Burhanuddin (me) am testing on a singulaar laptop
        #!!!!NOTE: REMOVE WHEN TESTING WITH MULTIPLE DEVICES!!!11
        for port in range(5000, 5010):
            self.sock.sendto(data, (self.broadcast_ip, port))

    # ------------------------------------------------------------------
    # 3) RECEIVE  (the UI calls this in an endless loop on its own thread)
    # ------------------------------------------------------------------
    def receive_message(self):
        """Waits up to 1 second for a packet.
        Returns a message dict, or None if nothing displayable arrived."""
        if self.sock is None:
            time.sleep(0.2)
            return None
        try:
            data, _addr = self.sock.recvfrom(4096)
            print(data)
        except socket.timeout:
            return None
        except OSError:        # socket was closed while we were waiting
            return None

        try:
            payload = json.loads(data.decode("utf-8"))
            print(f"payload: {payload}")
        except (UnicodeDecodeError, json.JSONDecodeError):
            return None        # ignore unrelated traffic
        if not isinstance(payload, dict) or payload.get("application") != "educhat":
            return None

        kind = payload.get("message_type")

        # A chat message from our own subnet (or from ourselves)
        if kind == "communication":
            if not self._is_new(payload.get("message_id")):
                return None
            if self.role == "supernode":
                print("message recieved: broadcasting")
                self._send_to_other_supernodes(payload)
            return self._to_ui_dict(payload)

        # A supernode in ANOTHER subnet asking us to broadcast a message to ours
        if kind == "broadcast-request" and self.role == "supernode":
            inner = payload.get("payload")
            print(payload)
            if isinstance(inner, dict) and self._is_new(inner.get("message_id")):
                self.sock.sendto(json.dumps(inner).encode(),
                                 (self.broadcast_ip, LOCAL_PORT))
                return self._to_ui_dict(inner)

        return None

    # ------------------------------------------------------------------
    # helpers
    # ------------------------------------------------------------------
    def _send_to_other_supernodes(self, payload):
        """Supernode duty #1: forward a subnet message to every supernode."""
        relay = json.dumps({
            "application": "educhat",
            "message_type": "broadcast-request",
            "payload": payload,
        }).encode()
        print(f"in send to other supernodes: {payload}")
        for addr in self.supernodes.values():
            print(f"sending message to {addr} supernode")     # {name: (ip, port)} from the tracker
            self.sock.sendto(relay, tuple(addr))

    def _is_new(self, message_id):
        """True the first time we see a message id, False for repeats."""
        if message_id is None:
            return True
        if message_id in self._seen_ids:
            return False
        self._seen_ids.append(message_id)
        return True

    @staticmethod
    def _to_ui_dict(payload):
        """Convert a wire payload into the dict the UI expects."""
        return {
            "username": payload.get("public_id", "unknown"),
            "timestamp": payload.get("timestamp", time.time()),
            "message_content": payload.get("message", ""),
        }

    def close(self):
        if self.sock is not None:
            try:
                self.sock.close()
            except OSError:
                pass
            self.sock = None


# ----------------------------------------------------------------------------
# DemoNetwork: a fake network with the SAME three functions, for testing the UI
# without the tracker. Run the app with:  python educhat_desktop.py --demo
# ----------------------------------------------------------------------------
class DemoNetwork:
    def __init__(self, public_id="user-111"):
        self.public_id = public_id
        self._inbox = queue.Queue()

    def connect_to_educhat(self):
        time.sleep(0.8)                      # pretend to talk to a tracker
        return {"role": "user"}

    def send_message(self, text):
        self._inbox.put({"username": self.public_id, "timestamp": time.time(),
                         "message_content": text})
        # a fake friend replies one second later
        threading.Timer(1.0, lambda: self._inbox.put({
            "username": "demo-friend", "timestamp": time.time(),
            "message_content": "You said: " + text})).start()

    def receive_message(self):
        try:
            return self._inbox.get(timeout=1.0)
        except queue.Empty:
            return None

    def close(self):
        pass
