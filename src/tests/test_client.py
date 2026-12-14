"""In-memory vertical-slice tests for the client send and receive paths."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from typing import Any

from educhat.canonical import CanonicalJSONError, dump_bytes
from educhat.client import EduChatClient
from educhat.crypto import generate_signing_keypair, b64encode
from educhat.identity import Identity, IdentityStore
from educhat.network import NetworkInfo
from educhat.storage import Store

NETWORK = NetworkInfo(
    local_ip="10.7.42.5",
    subnet="10.7.42.0",
    prefix=24,
    broadcast="10.7.42.255",
)


class FakeEndpoint:
    def __init__(self) -> None:
        self.port = 5001
        self.sent: list[tuple[bytes, Any]] = []

    def broadcast_bytes(self, data: bytes, broadcast_ip: str, port: int) -> None:
        self.sent.append((data, (broadcast_ip, port)))

    def send_bytes(self, data: bytes, address: Any) -> None:
        self.sent.append((data, address))

    def send(self, packet: dict[str, Any], address: Any, limit: int = 1200) -> None:
        self.sent.append((dump_bytes(packet), address))

    def close(self) -> None:
        return None


def _client(directory: Path, name: str, ip: str = "10.7.42.5") -> tuple[EduChatClient, FakeEndpoint]:
    identity = Identity.create(name)
    store = Store(directory / f"{name}.json")
    network = NetworkInfo(
        local_ip=ip,
        subnet=NETWORK.subnet,
        prefix=NETWORK.prefix,
        broadcast=NETWORK.broadcast,
    )
    client = EduChatClient(
        identity,
        IdentityStore(directory / f"{name}-identity.json"),
        store,
        tracker_public_id=b64encode(generate_signing_keypair().public),
        network=network,
    )
    endpoint = FakeEndpoint()
    client._udp = endpoint  # type: ignore[assignment]
    client._running = True
    client.role = "user"
    client.subnet = network.subnet
    client.prefix = network.prefix
    return client, endpoint


class ClientGroupChatTests(unittest.TestCase):
    def test_send_then_receive_a_vlan_message(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            sender, sender_endpoint = _client(root, "sender")
            receiver, _receiver_endpoint = _client(root, "receiver", ip="10.7.42.6")
            received: list[dict[str, Any]] = []
            receiver.on_message = received.append

            message = sender.send_group_message("Is the lab open?", "vlan")
            self.assertEqual(message["content"], "Is the lab open?")
            self.assertEqual(len(sender_endpoint.sent), 1)
            data, _address = sender_endpoint.sent[0]
            self.assertLessEqual(len(data), 1200)

            receiver._handle_datagram(data, ("10.7.42.5", 5001))
            self.assertEqual(len(received), 1)
            self.assertEqual(received[0]["content"], "Is the lab open?")
            self.assertEqual(received[0]["senderId"], sender.public_id)

    def test_duplicate_datagram_is_dropped(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            sender, sender_endpoint = _client(root, "sender")
            receiver, _ = _client(root, "receiver", ip="10.7.42.6")
            sender.send_group_message("hello", "vlan")
            data, _address = sender_endpoint.sent[0]
            receiver._handle_datagram(data, ("10.7.42.5", 5001))
            receiver._handle_datagram(data, ("10.7.42.5", 5001))
            self.assertEqual(len(receiver.messages("vlan")), 1)

    def test_outside_subnet_datagram_is_dropped(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            sender, sender_endpoint = _client(root, "sender")
            receiver, _ = _client(root, "receiver")
            sender.send_group_message("hello", "vlan")
            data, _address = sender_endpoint.sent[0]
            receiver._handle_datagram(data, ("10.7.43.9", 5001))
            self.assertEqual(receiver.messages("vlan"), [])

    def test_bad_signature_is_dropped(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            sender, sender_endpoint = _client(root, "sender")
            receiver, _ = _client(root, "receiver", ip="10.7.42.6")
            sender.send_group_message("hello", "vlan")
            data, _address = sender_endpoint.sent[0]
            tampered = data.replace(b"hello", b"jello")
            self.assertNotEqual(tampered, data)
            receiver._handle_datagram(tampered, ("10.7.42.5", 5001))
            self.assertEqual(receiver.messages("vlan"), [])

    def test_too_much_escaping_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            sender, sender_endpoint = _client(Path(directory), "sender")
            with self.assertRaises(CanonicalJSONError):
                sender.send_group_message('"' * 350, "vlan")
            self.assertEqual(sender_endpoint.sent, [])


if __name__ == "__main__":
    unittest.main()
