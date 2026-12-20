"""Cross-subnet relay and history catch-up behavior tests."""

from __future__ import annotations

import socket
import tempfile
import threading
import time
import unittest
import uuid
from pathlib import Path
from typing import Any, Callable
from unittest.mock import patch

from educhat.canonical import dump_bytes
from educhat.client import EduChatClient
from educhat.crypto import b64encode, generate_signing_keypair
from educhat.envelope import build_device_packet, decode_datagram
from educhat.identity import Identity, IdentityStore
from educhat.network import Address, NetworkInfo, recv_frame_header, send_frame
from educhat.storage import Store
from educhat.tracker import TrackerServer, TrackerState

NET_A = NetworkInfo(
    local_ip="10.7.42.1",
    subnet="10.7.42.0",
    prefix=24,
    broadcast="10.7.42.255",
)
NET_B = NetworkInfo(
    local_ip="10.7.43.1",
    subnet="10.7.43.0",
    prefix=24,
    broadcast="10.7.43.255",
)
SOURCE_A: Address = ("10.7.42.1", 5001)
SOURCE_B: Address = ("10.7.43.1", 5001)


class RecordingEndpoint:
    def __init__(self) -> None:
        self.port = 5001
        self.sent: list[tuple[bytes, Any, dict[str, Any]]] = []
        self.broadcasts: list[bytes] = []
        self.on_send: Callable[[dict[str, Any], Any], None] | None = None

    def broadcast_bytes(self, data: bytes, broadcast_ip: str, port: int) -> None:
        self.broadcasts.append(data)

    def send_bytes(self, data: bytes, address: Any) -> None:
        self.sent.append((data, address, {}))

    def send(self, packet: dict[str, Any], address: Any, limit: int = 1200) -> None:
        self.sent.append((dump_bytes(packet), address, packet))
        if self.on_send is not None:
            self.on_send(packet, address)

    def close(self) -> None:
        return None


def _client(
    directory: Path,
    name: str,
    network: NetworkInfo,
    *,
    role: str = "user",
) -> tuple[EduChatClient, RecordingEndpoint]:
    identity = Identity.create(name)
    client = EduChatClient(
        identity,
        IdentityStore(directory / f"{name}-identity.json"),
        Store(directory / f"{name}.json"),
        tracker_public_id=b64encode(generate_signing_keypair().public),
        network=network,
    )
    endpoint = RecordingEndpoint()
    client._udp = endpoint  # type: ignore[assignment]
    client._running = True
    client.role = role
    client.subnet = network.subnet
    client.prefix = network.prefix
    client.tracker_address = ("10.7.42.9", 5000)
    client.tracker_boot_id = 1
    client.map_epoch = 1
    if role == "supernode":
        client.local_supernode = {
            "public_id": client.public_id,
            "address": f"{network.local_ip}:5001",
        }
    return client, endpoint


def _register(
    state: TrackerState,
    identity: Identity,
    source: Address,
    subnet: str,
) -> None:
    nonce = str(uuid.uuid4())
    request = build_device_packet(
        signing_key=identity.signing_private,
        public_id=identity.public_id,
        message_type="connection-request",
        seq=1,
        request_nonce=nonce,
    )
    challenge = state.register_request(request, source)
    confirm = build_device_packet(
        signing_key=identity.signing_private,
        public_id=identity.public_id,
        message_type="connection-confirm",
        seq=2,
        request_nonce=nonce,
        fields={
            "challenge": challenge["challenge"],
            "encryption_key": identity.encryption_public_b64,
            "subnet": subnet,
            "prefix": 24,
            "listen_port": source[1],
        },
    )
    state.register_confirm(confirm, source)


class MapFreshnessTests(unittest.TestCase):
    def test_existing_supernode_gets_update_when_second_supernode_registers(self) -> None:
        tracker_key = generate_signing_keypair()
        signing_key = tracker_key.private
        tracker_public = tracker_key.public
        state = TrackerState(signing_key, b64encode(tracker_public))
        server = TrackerServer(state=state, announce=False)
        endpoint = RecordingEndpoint()
        server.endpoint = endpoint  # type: ignore[assignment]

        first = Identity.create("SN-A")
        second = Identity.create("SN-B")
        _register(state, first, SOURCE_A, NET_A.subnet)
        while not server._tx_queue.empty():
            server._tx_queue.get(timeout=0.1)

        nonce = str(uuid.uuid4())
        request = build_device_packet(
            signing_key=second.signing_private,
            public_id=second.public_id,
            message_type="connection-request",
            seq=1,
            request_nonce=nonce,
        )
        server._receive(dump_bytes(request), SOURCE_B)
        challenge_packets = [packet for _, _, packet in endpoint.sent if packet.get("message_type") == "connection-challenge"]
        self.assertEqual(len(challenge_packets), 1)
        confirm = build_device_packet(
            signing_key=second.signing_private,
            public_id=second.public_id,
            message_type="connection-confirm",
            seq=2,
            request_nonce=nonce,
            fields={
                "challenge": challenge_packets[0]["challenge"],
                "encryption_key": second.encryption_public_b64,
                "subnet": NET_B.subnet,
                "prefix": 24,
                "listen_port": SOURCE_B[1],
            },
        )
        server._receive(dump_bytes(confirm), SOURCE_B)

        updates = []
        while not server._tx_queue.empty():
            updates.append(server._tx_queue.get(timeout=0.1))
        addressed_to_first = [packet for payload, address, packet in [
            (data, addr, decode_datagram(data)) for data, addr in updates
        ] if address == SOURCE_A and packet.get("message_type") == "supernode-update"]
        self.assertTrue(addressed_to_first)
        self.assertTrue(any(NET_B.subnet in packet.get("entries", {}) for packet in addressed_to_first))


class TwoSubnetRelayTests(unittest.TestCase):
    def test_university_crosses_subnets_and_vlan_stays_local(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            sender, sender_endpoint = _client(root, "sender-sn", NET_A, role="supernode")
            receiver, receiver_endpoint = _client(root, "receiver-sn", NET_B, role="supernode")
            sender.map_epoch = 2
            receiver.map_epoch = 2
            sender._map_entries = {
                NET_A.subnet: {"public_id": sender.public_id, "address": "10.7.42.1:5001"},
                NET_B.subnet: {"public_id": receiver.public_id, "address": "10.7.43.1:5001"},
            }
            receiver._map_entries = dict(sender._map_entries)
            messages: list[dict[str, Any]] = []
            receiver.on_message = messages.append

            with patch("educhat.client.RELAY_RETRY_MS", 1000):
                sender.send_group_message("cross subnet", "university")
                time.sleep(0.05)
                relays = [
                    packet
                    for _, _, packet in sender_endpoint.sent
                    if packet.get("message_type") == "broadcast-request"
                ]
                self.assertEqual(len(relays), 1)
                self.assertEqual(relays[0].get("origin_subnet"), NET_A.subnet)
                self.assertEqual(
                    [packet for _, _, packet in sender_endpoint.sent if packet.get("message_type") == "relay-ack"],
                    [],
                )

                receiver._handle_datagram(dump_bytes(relays[0]), SOURCE_A)
                self.assertEqual(len(receiver.messages("university")), 1)
                self.assertEqual(len(receiver_endpoint.broadcasts), 1)
                ack = [packet for _, _, packet in receiver_endpoint.sent if packet.get("message_type") == "relay-ack"]
                self.assertEqual(len(ack), 1)

                receiver._handle_datagram(dump_bytes(relays[0]), SOURCE_A)
                self.assertEqual(len(receiver.messages("university")), 1)
                self.assertEqual(len(receiver_endpoint.broadcasts), 1)
                self.assertEqual(
                    len([packet for _, _, packet in receiver_endpoint.sent if packet.get("message_type") == "relay-ack"]),
                    2,
                )

                sender._handle_datagram(dump_bytes(ack[0]), SOURCE_B)

                relay_count = len(sender_endpoint.sent)
                sender.send_group_message("local only", "vlan")
                time.sleep(0.05)
                self.assertEqual(len(sender_endpoint.sent), relay_count)
                self.assertEqual(receiver.messages("vlan"), [])
                self.assertEqual(len(messages), 1)


class RelayAckTimeoutTests(unittest.TestCase):
    def test_missing_relay_ack_triggers_one_rate_limited_check(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            client, endpoint = _client(Path(directory), "sender", NET_A)
            client.local_supernode = {
                "public_id": "local-supernode",
                "address": "10.7.42.1:5001",
            }
            with patch("educhat.client.RELAY_ACK_TIMEOUT_MS", 10), patch(
                "educhat.client.SUPERNODE_CHECK_INTERVAL_MS", 10_000
            ), patch("educhat.client.SUPERNODE_CHECK_TIMEOUT_MS", 10):
                client._watch_local_relay_ack("missing-message")
                client._watch_local_relay_ack("missing-message")
            checks = [
                packet
                for _, _, packet in endpoint.sent
                if packet.get("message_type") == "supernode-check"
            ]
            self.assertEqual(len(checks), 1)
            self.assertEqual(checks[0].get("reason"), "relay-timeout")


class HistoryCatchUpTests(unittest.TestCase):
    def _supernode_with_history(self, root: Path) -> EduChatClient:
        supernode, _ = _client(root, "history-sn", NET_A, role="supernode")
        supernode.send_group_message("first", "vlan")
        supernode.send_group_message("second", "university")
        return supernode

    def _fake_tcp(self, supernode: EduChatClient, responses: list[dict[str, Any]]) -> Callable[..., dict[str, Any]]:
        def request(_address: Address, packet: dict[str, Any], max_header: int) -> dict[str, Any]:
            client_socket, server_socket = socket.socketpair()
            errors: list[BaseException] = []

            def serve() -> None:
                try:
                    supernode._handle_tcp(server_socket, SOURCE_A)
                except BaseException as error:
                    errors.append(error)
                finally:
                    server_socket.close()

            thread = threading.Thread(target=serve, daemon=True)
            thread.start()
            send_frame(client_socket, packet)
            response = recv_frame_header(client_socket, max_header)
            thread.join(timeout=1)
            client_socket.close()
            if errors:
                raise errors[0]
            responses.append(response)
            return response

        return request

    def test_fresh_node_catches_up_and_ignores_duplicate_history(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            supernode = self._supernode_with_history(root)
            fresh, _ = _client(root, "fresh", NET_A)
            fresh.tracker_boot_id = 1
            fresh.local_supernode = {
                "public_id": supernode.public_id,
                "address": "10.7.42.1:5001",
            }
            fresh._replay.accept(supernode.public_id, 100)
            delivered: list[dict[str, Any]] = []
            fresh.on_message = delivered.append
            responses: list[dict[str, Any]] = []

            with patch("educhat.client.tcp_request", self._fake_tcp(supernode, responses)):
                fresh._sync_history()

            self.assertEqual(len(responses), 1)
            self.assertEqual(responses[0].get("message_type"), "history-response")
            self.assertEqual(len(fresh.messages("vlan")), 1)
            self.assertEqual(len(fresh.messages("university")), 1)
            self.assertEqual(len(delivered), 2)

            fresh._merge_history(responses[0])
            self.assertEqual(len(fresh.messages("vlan")), 1)
            self.assertEqual(len(fresh.messages("university")), 1)

    def test_history_failure_triggers_one_supernode_check(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            fresh, _ = _client(Path(directory), "fresh", NET_A)
            fresh.local_supernode = {
                "public_id": "history-sn",
                "address": "10.7.42.1:5001",
            }
            with patch("educhat.client.tcp_request", side_effect=OSError("offline")), patch.object(
                fresh, "supernode_check"
            ) as check:
                fresh._sync_history()
            check.assert_called_once_with("history-timeout")


class RecoveryTests(unittest.TestCase):
    def test_inventory_nack_and_recovery_restore_an_old_message(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            supernode, supernode_endpoint = _client(root, "recovery-sn", NET_A, role="supernode")
            receiver, receiver_endpoint = _client(root, "recovery-client", NET_A)
            receiver.local_supernode = {
                "public_id": supernode.public_id,
                "address": "10.7.42.1:5001",
            }
            first = supernode.send_group_message("known", "vlan")
            second = supernode.send_group_message("missing", "vlan")
            first_packet = supernode.store.message_by_id(first["id"])["packet"]
            receiver._handle_datagram(dump_bytes(first_packet), SOURCE_A)
            receiver._replay.accept(supernode.public_id, 100)
            self.assertEqual(len(receiver.messages("vlan")), 1)

            supernode._send_inventory()
            inventories = [
                data
                for data in supernode_endpoint.broadcasts
                if decode_datagram(data).get("message_type") == "inventory"
                and decode_datagram(data).get("channel") == "vlan"
            ]
            for data in inventories:
                receiver._handle_datagram(data, SOURCE_A)

            nacks = [packet for _, _, packet in receiver_endpoint.sent if packet.get("message_type") == "nack"]
            self.assertEqual(len(nacks), 1)
            self.assertEqual(nacks[0]["missing_ids"], [second["id"]])

            receiver_source: Address = ("10.7.42.6", 5001)
            supernode._handle_datagram(dump_bytes(nacks[0]), receiver_source)
            responses = [
                packet
                for _, _, packet in supernode_endpoint.sent
                if packet.get("message_type") == "recovery-response"
            ]
            self.assertEqual(len(responses), 1)

            receiver._handle_datagram(dump_bytes(responses[0]), SOURCE_A)
            receiver._handle_datagram(dump_bytes(responses[0]), SOURCE_A)
            self.assertEqual(len(receiver.messages("vlan")), 2)
            self.assertEqual(
                [message["content"] for message in receiver.messages("vlan")],
                ["known", "missing"],
            )

    def test_recovery_from_a_non_supernode_is_ignored(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            supernode, _ = _client(root, "recovery-sn", NET_A, role="supernode")
            receiver, receiver_endpoint = _client(root, "recovery-client", NET_A)
            receiver.local_supernode = {
                "public_id": supernode.public_id,
                "address": "10.7.42.1:5001",
            }
            stranger = Identity.create("stranger")
            local_message = supernode.send_group_message("local", "vlan")
            payload = supernode.store.message_by_id(local_message["id"])["packet"]
            recovery = build_device_packet(
                signing_key=stranger.signing_private,
                public_id=stranger.public_id,
                message_type="recovery-response",
                seq=1,
                fields={"payload": payload},
            )
            receiver._handle_datagram(dump_bytes(recovery), SOURCE_A)
            self.assertEqual(receiver.messages("vlan"), [])

            inventory = build_device_packet(
                signing_key=stranger.signing_private,
                public_id=stranger.public_id,
                message_type="inventory",
                seq=1,
                fields={
                    "inventory_id": str(uuid.uuid4()),
                    "channel": "vlan",
                    "chunk_index": 0,
                    "chunk_count": 1,
                    "message_ids": ["missing-1"],
                },
            )
            receiver._handle_datagram(dump_bytes(inventory), SOURCE_A)
            self.assertEqual(receiver_endpoint.sent, [])

            bad_nack = build_device_packet(
                signing_key=stranger.signing_private,
                public_id=stranger.public_id,
                message_type="nack",
                seq=1,
                fields={"target_id": "someone-else", "missing_ids": ["missing-1"]},
            )
            supernode._handle_datagram(dump_bytes(bad_nack), ("10.7.42.6", 5001))
            self.assertEqual(
                [packet for _, _, packet in supernode._udp.sent if packet.get("message_type") == "recovery-response"],
                [],
            )

    def test_more_than_twenty_missing_ids_uses_tcp_history(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            supernode, supernode_endpoint = _client(root, "recovery-sn", NET_A, role="supernode")
            receiver, receiver_endpoint = _client(root, "recovery-client", NET_A)
            receiver.local_supernode = {
                "public_id": supernode.public_id,
                "address": "10.7.42.1:5001",
            }
            for index in range(21):
                supernode.send_group_message(f"m{index}", "vlan")
            supernode._send_inventory()
            inventories = [
                decode_datagram(data)
                for data in supernode_endpoint.broadcasts
                if decode_datagram(data).get("message_type") == "inventory"
                and decode_datagram(data).get("channel") == "vlan"
            ]
            self.assertEqual(len(inventories), 3)

            with patch.object(receiver, "_sync_history") as sync:
                for packet in inventories:
                    receiver._handle_datagram(dump_bytes(packet), SOURCE_A)
            sync.assert_called_once_with()
            self.assertEqual(
                [packet for _, _, packet in receiver_endpoint.sent if packet.get("message_type") == "nack"],
                [],
            )


if __name__ == "__main__":
    unittest.main()
