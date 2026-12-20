"""Replay, sequence, seen-window, and text-limit integration tests."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from educhat.client import EduChatClient
from educhat.crypto import generate_signing_keypair, b64encode
from educhat.identity import Identity, IdentityStore
from educhat.network import NetworkInfo
from educhat.storage import Store

NETWORK = NetworkInfo(local_ip="10.7.42.6", subnet="10.7.42.0", prefix=24, broadcast="10.7.42.255")
SENDER_IP = "10.7.42.5"


class FakeEndpoint:
    port = 5001

    def send(self, packet, address, limit=1200):  # pragma: no cover - not used
        return None

    def close(self) -> None:
        return None


def _make_client(root: Path) -> EduChatClient:
    identity = Identity.create("receiver")
    client = EduChatClient(
        identity,
        IdentityStore(root / "identity.json"),
        Store(root / "state.json"),
        tracker_public_id=b64encode(generate_signing_keypair().public),
        network=NETWORK,
    )
    client._udp = FakeEndpoint()  # type: ignore[assignment]
    client._running = True
    return client


def _group(sender: Identity, *, seq: int, message_id: str, text: str = "hello") -> dict:
    from educhat.envelope import build_device_packet

    return build_device_packet(
        signing_key=sender.signing_private,
        public_id=sender.public_id,
        message_type="group-message",
        seq=seq,
        message_id=message_id,
        timestamp_ms=1733580000000 + seq,
        fields={"channel": "vlan", "display_name": sender.display_name, "message": text},
    )


class SequenceIntegrationTests(unittest.TestCase):
    def test_out_of_order_inside_window_is_accepted_once(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            client = _make_client(Path(directory))
            sender = Identity.create("sender")
            two = _group(sender, seq=2, message_id="m2")
            one = _group(sender, seq=1, message_id="m1")
            client._handle_datagram(__import__("educhat.canonical", fromlist=["dump_bytes"]).dump_bytes(two), (SENDER_IP, 5001))
            client._handle_datagram(__import__("educhat.canonical", fromlist=["dump_bytes"]).dump_bytes(one), (SENDER_IP, 5001))
            client._handle_datagram(__import__("educhat.canonical", fromlist=["dump_bytes"]).dump_bytes(one), (SENDER_IP, 5001))
            self.assertEqual([m["senderSeq"] for m in client.messages("vlan")], [2, 1])

    def test_seq_older_than_window_is_dropped(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            client = _make_client(Path(directory))
            sender = Identity.create("sender")
            dump = __import__("educhat.canonical", fromlist=["dump_bytes"]).dump_bytes
            client._handle_datagram(dump(_group(sender, seq=70, message_id="m70")), (SENDER_IP, 5001))
            client._handle_datagram(dump(_group(sender, seq=1, message_id="m1")), (SENDER_IP, 5001))
            self.assertEqual([m["senderSeq"] for m in client.messages("vlan")], [70])

    def test_duplicate_message_id_is_dropped_by_seen_window(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            client = _make_client(Path(directory))
            sender = Identity.create("sender")
            dump = __import__("educhat.canonical", fromlist=["dump_bytes"]).dump_bytes
            client._handle_datagram(dump(_group(sender, seq=1, message_id="same")), (SENDER_IP, 5001))
            other = Identity.create("other")
            client._handle_datagram(dump(_group(other, seq=1, message_id="same")), (SENDER_IP, 5001))
            self.assertEqual(len(client.messages("vlan")), 1)


if __name__ == "__main__":
    unittest.main()
