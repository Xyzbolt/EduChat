"""Tracker reset and no-heartbeat failover integration tests."""

from __future__ import annotations

import tempfile
import time
import unittest
import uuid
from pathlib import Path
from typing import Any, Callable
from unittest.mock import patch

from educhat.canonical import dump_bytes
from educhat.client import EduChatClient
from educhat.crypto import b64encode, generate_signing_keypair
from educhat.envelope import build_device_packet, decode_datagram, verify_tracker_packet
from educhat.identity import Identity, IdentityStore
from educhat.network import Address, NetworkInfo
from educhat.storage import Store
from educhat.tracker import TrackerServer, TrackerState

NETWORK = NetworkInfo(
    local_ip="10.7.42.1",
    subnet="10.7.42.0",
    prefix=24,
    broadcast="10.7.42.255",
)
TRACKER_SOURCE: Address = ("10.7.42.9", 5000)
NODE_SOURCE: Address = ("10.7.42.5", 5001)
A_SOURCE: Address = ("10.7.42.1", 5001)
B_SOURCE: Address = ("10.7.42.2", 5001)
C_SOURCE: Address = ("10.7.42.3", 5001)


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


def _client(directory: Path, name: str, *, role: str = "user") -> tuple[EduChatClient, RecordingEndpoint]:
    identity = Identity.create(name)
    client = EduChatClient(
        identity,
        IdentityStore(directory / f"{name}-identity.json"),
        Store(directory / f"{name}.json"),
        tracker_public_id="unused",
        network=NETWORK,
    )
    endpoint = RecordingEndpoint()
    client._udp = endpoint  # type: ignore[assignment]
    client._running = True
    client.role = role
    client.subnet = NETWORK.subnet
    client.prefix = NETWORK.prefix
    client.tracker_address = TRACKER_SOURCE
    client.tracker_boot_id = 1
    return client, endpoint


def _register(state: TrackerState, identity: Identity, source: Address, subnet: str) -> dict[str, Any]:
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
    response, _ = state.register_confirm(confirm, source)
    return response


class TrackerResetTests(unittest.TestCase):
    def test_reset_broadcasts_three_times_and_re_registration_restores_lookup(self) -> None:
        tracker_key = generate_signing_keypair()
        tracker_public_id = b64encode(tracker_key.public)
        old_state = TrackerState(tracker_key.private, tracker_public_id, boot_id=1)
        server = TrackerServer(state=old_state, network=NETWORK, announce=False)
        endpoint = RecordingEndpoint()
        server.endpoint = endpoint  # type: ignore[assignment]

        with tempfile.TemporaryDirectory() as directory:
            client, client_endpoint = _client(Path(directory), "reset-client")
            client.tracker_public_id = tracker_public_id
            _register(old_state, client.identity, NODE_SOURCE, NETWORK.subnet)

            new_state = TrackerState(tracker_key.private, tracker_public_id, boot_id=2)
            server.state = new_state
            with patch("educhat.tracker.TRACKER_RESET_GAP_MS", 0):
                server._send_reset()
            self.assertEqual(len(endpoint.sent), 6)
            payloads = {data for data, _, _ in endpoint.sent}
            self.assertEqual(len(payloads), 1)
            reset = decode_datagram(next(iter(payloads)))
            self.assertEqual(reset.get("message_type"), "tracker-reset")
            self.assertTrue(verify_tracker_packet(reset, tracker_public_id))

            probe = Identity.create("probe")
            lookup = build_device_packet(
                signing_key=probe.signing_private,
                public_id=probe.public_id,
                message_type="lookup-request",
                seq=1,
                request_nonce=str(uuid.uuid4()),
                fields={"target_id": client.public_id},
            )
            self.assertFalse(new_state.lookup(lookup, NODE_SOURCE)["found"])

            def route(packet: dict[str, Any], _address: Any) -> None:
                message_type = packet.get("message_type")
                if message_type == "connection-request":
                    challenge = new_state.register_request(packet, NODE_SOURCE)
                    client._handle_datagram(dump_bytes(challenge), TRACKER_SOURCE)
                elif message_type == "connection-confirm":
                    response, _ = new_state.register_confirm(packet, NODE_SOURCE)
                    client._handle_datagram(dump_bytes(response), TRACKER_SOURCE)

            client_endpoint.on_send = route
            with patch.object(client, "reconnect"), patch("educhat.client.random.uniform", return_value=0):
                client._handle_datagram(next(iter(payloads)), TRACKER_SOURCE)
                time.sleep(0.02)
            self.assertEqual(client.tracker_boot_id, 2)
            self.assertEqual(client._map_entries, {})

            client._register_with(TRACKER_SOURCE)
            self.assertTrue(new_state.lookup(lookup, NODE_SOURCE)["found"])


class FailoverTests(unittest.TestCase):
    def test_missing_supernode_is_replaced_without_any_heartbeat(self) -> None:
        tracker_key = generate_signing_keypair()
        tracker_public_id = b64encode(tracker_key.public)
        state = TrackerState(tracker_key.private, tracker_public_id, boot_id=1)
        server = TrackerServer(state=state, network=NETWORK, announce=False)
        server.endpoint = RecordingEndpoint()  # type: ignore[assignment]

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            failed, _ = _client(root, "failed-sn", role="supernode")
            candidate, candidate_endpoint = _client(root, "candidate")
            requester, _ = _client(root, "requester")
            for client in (failed, candidate, requester):
                client.tracker_public_id = tracker_public_id

            failed_response = _register(state, failed.identity, A_SOURCE, NETWORK.subnet)
            self.assertEqual(failed_response["role"], "supernode")
            _register(state, candidate.identity, B_SOURCE, NETWORK.subnet)
            _register(state, requester.identity, C_SOURCE, NETWORK.subnet)
            requester.local_supernode = {
                "public_id": failed.public_id,
                "address": "10.7.42.1:5001",
            }
            candidate.map_epoch = state.map_epoch

            def tracker_send(packet: dict[str, Any], address: Any) -> None:
                if address == B_SOURCE and packet.get("message_type") == "supernode-offer":
                    candidate._handle_datagram(dump_bytes(packet), TRACKER_SOURCE)

            def candidate_send(packet: dict[str, Any], _address: Any) -> None:
                if packet.get("message_type") == "supernode-accept":
                    server._receive(dump_bytes(packet), B_SOURCE)

            candidate_endpoint.on_send = candidate_send
            # The server endpoint's send hook routes the tracker offer to the candidate.
            typed_endpoint = server.endpoint
            assert isinstance(typed_endpoint, RecordingEndpoint)
            typed_endpoint.on_send = tracker_send

            check = build_device_packet(
                signing_key=requester.identity.signing_private,
                public_id=requester.public_id,
                message_type="supernode-check",
                seq=10,
                request_nonce=str(uuid.uuid4()),
                fields={"supernode_id": failed.public_id, "reason": "relay-timeout"},
            )
            with patch("educhat.tracker.SUPERNODE_PROBE_TIMEOUT_MS", 20), patch(
                "educhat.tracker.SUPERNODE_OFFER_TIMEOUT_MS", 20
            ):
                server._handle_check(check, C_SOURCE)

            self.assertEqual(state.subnet_map[NETWORK.subnet], candidate.public_id)
            updates = []
            while not server._tx_queue.empty():
                data, address = server._tx_queue.get(timeout=0.1)
                updates.append((decode_datagram(data), address))
            local_updates = [
                packet
                for packet, address in updates
                if packet.get("message_type") == "supernode-update" and address == C_SOURCE
            ]
            self.assertTrue(local_updates)
            for packet in local_updates:
                requester._handle_datagram(dump_bytes(packet), TRACKER_SOURCE)
            self.assertEqual(
                requester.local_supernode.get("public_id") if requester.local_supernode else None,
                candidate.public_id,
            )


if __name__ == "__main__":
    unittest.main()
