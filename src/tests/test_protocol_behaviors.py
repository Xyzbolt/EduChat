"""In-memory protocol behavior tests for relay, DM, presence, and tracker state."""

from __future__ import annotations

import tempfile
import threading
import unittest
import uuid
from pathlib import Path
from typing import Any, Callable
from unittest.mock import patch

from educhat import crypto
from educhat.canonical import dump_bytes
from educhat.client import EduChatClient
from educhat.constants import DM_PACKET_MAX
from educhat.envelope import build_device_packet, build_tracker_packet, encode_packet
from educhat.identity import Identity, IdentityStore
from educhat.network import Address, NetworkInfo
from educhat.storage import Store, dm_conversation_id
from educhat.tracker import TrackerError, TrackerState

NETWORK = NetworkInfo(
    local_ip="10.7.42.6",
    subnet="10.7.42.0",
    prefix=24,
    broadcast="10.7.42.255",
)
TRACKER_SOURCE: Address = ("10.7.42.1", 5000)
PEER_SOURCE: Address = ("10.7.42.5", 5001)


class RecordingEndpoint:
    """UDP endpoint that records bytes and can inject replies synchronously."""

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
        self.sent.append((encode_packet(packet, limit), address, packet))
        if self.on_send is not None:
            self.on_send(packet, address)

    def close(self) -> None:
        return None


def _client(
    directory: Path,
    name: str,
    *,
    role: str = "user",
    tracker_keypair: crypto.KeyPair | None = None,
) -> tuple[EduChatClient, RecordingEndpoint, Identity, crypto.KeyPair]:
    identity = Identity.create(name)
    tracker = tracker_keypair or crypto.generate_signing_keypair()
    client = EduChatClient(
        identity,
        IdentityStore(directory / f"{name}-identity.json"),
        Store(directory / f"{name}.json"),
        tracker_public_id=crypto.b64encode(tracker.public),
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
    client.map_epoch = 1
    return client, endpoint, identity, tracker


def _device(
    identity: Identity,
    message_type: str,
    fields: dict[str, Any] | None = None,
    *,
    seq: int = 1,
    request_nonce: str | None = None,
    message_id: str | None = None,
) -> dict[str, Any]:
    return build_device_packet(
        signing_key=identity.signing_private,
        public_id=identity.public_id,
        message_type=message_type,
        seq=seq,
        fields=fields,
        request_nonce=request_nonce,
        message_id=message_id,
    )


def _deliver(client: EduChatClient, packet: dict[str, Any], source: Address = PEER_SOURCE) -> None:
    client._handle_datagram(dump_bytes(packet), source)


def _group_payload(identity: Identity, message_id: str, channel: str) -> dict[str, Any]:
    return _device(
        identity,
        "group-message",
        {
            "channel": channel,
            "display_name": identity.display_name,
            "message": "hello",
        },
        seq=1,
        message_id=message_id,
    )


def _broadcast_request(
    sender: Identity,
    payload: dict[str, Any],
    *,
    origin_subnet: str = "10.7.42.0",
) -> dict[str, Any]:
    return _device(
        sender,
        "broadcast-request",
        {
            "payload": payload,
            "origin_subnet": origin_subnet,
            "map_epoch": 1,
        },
        seq=2,
    )


def _register(
    state: TrackerState,
    identity: Identity,
    source: Address,
    *,
    seq: int = 1,
    subnet: str,
    prefix: int = 24,
) -> dict[str, Any]:
    nonce = str(uuid.uuid4())
    request = _device(
        identity,
        "connection-request",
        seq=seq,
        request_nonce=nonce,
    )
    challenge = state.register_request(request, source)
    confirm = _device(
        identity,
        "connection-confirm",
        {
            "challenge": challenge["challenge"],
            "encryption_key": identity.encryption_public_b64,
            "subnet": subnet,
            "prefix": prefix,
            "listen_port": source[1],
        },
        seq=seq + 1,
        request_nonce=nonce,
    )
    response, _ = state.register_confirm(confirm, source)
    return response


class RelayTests(unittest.TestCase):
    def test_relay_ack_requires_known_supernode_and_matching_id(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            client, _, peer, _ = _client(Path(directory), "receiver", role="supernode")
            client.local_supernode = {
                "public_id": peer.public_id,
                "address": "10.7.42.5:5001",
            }
            waiter = client._register_ack_waiter("message-1", {peer.public_id})
            stranger = Identity.create("stranger")

            _deliver(client, _device(peer, "relay-ack", {"ack_message_id": "wrong", "channel": "university"}))
            self.assertFalse(waiter["event"].is_set())
            _deliver(client, _device(stranger, "relay-ack", {"ack_message_id": "message-1", "channel": "university"}))
            self.assertFalse(waiter["event"].is_set())
            _deliver(client, _device(peer, "relay-ack", {"ack_message_id": "message-1", "channel": "university"}))
            self.assertTrue(waiter["event"].is_set())
            client._remove_ack_waiter(waiter)

    def test_broadcast_request_from_non_supernode_is_dropped(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            client, _, peer, _ = _client(Path(directory), "receiver")
            sender = Identity.create("sender")
            outer = _broadcast_request(peer, _group_payload(sender, "inner-1", "university"))
            _deliver(client, outer)
            self.assertEqual(client.messages("university"), [])

    def test_broadcast_request_carrying_vlan_message_is_dropped(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            client, _, peer, _ = _client(Path(directory), "receiver", role="supernode")
            client._map_entries["10.7.42.0"] = {
                "public_id": peer.public_id,
                "address": "10.7.42.5:5001",
            }
            sender = Identity.create("sender")
            payload = _group_payload(sender, "inner-vlan", "vlan")
            _deliver(client, _broadcast_request(peer, payload))
            self.assertEqual(client.messages("vlan"), [])

    def test_duplicate_broadcast_request_is_acked_but_not_rebroadcast(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            client, endpoint, peer, _ = _client(Path(directory), "receiver", role="supernode")
            client._map_entries["10.7.42.0"] = {
                "public_id": peer.public_id,
                "address": "10.7.42.5:5001",
            }
            sender = Identity.create("sender")
            payload = _group_payload(sender, "inner-university", "university")
            outer = _broadcast_request(peer, payload)

            _deliver(client, outer)
            _deliver(client, outer)

            self.assertEqual(len(client.messages("university")), 1)
            self.assertEqual(len(endpoint.broadcasts), 1)
            acks = [packet for _, _, packet in endpoint.sent if packet.get("message_type") == "relay-ack"]
            self.assertEqual(len(acks), 2)


class PresenceTests(unittest.TestCase):
    def _probe(
        self,
        client: EduChatClient,
        endpoint: RecordingEndpoint,
        peer: Identity,
        *,
        signer: Identity | None = None,
        target_id: str | None = None,
        nonce: str | None = None,
    ) -> bool:
        responder = signer or peer

        def reply(request: dict[str, Any], _address: Any) -> None:
            request_nonce = request.get("request_nonce")
            if nonce is not None:
                request_nonce = nonce
            response = _device(
                responder,
                "presence-response",
                {
                    "target_id": target_id if target_id is not None else peer.public_id,
                    "subnet": "10.7.42.0",
                },
                seq=2,
                request_nonce=request_nonce if isinstance(request_nonce, str) else None,
            )
            _deliver(client, response)

        endpoint.on_send = reply
        return client._send_presence(peer.public_id, PEER_SOURCE)

    def test_presence_response_within_timeout_is_reachable(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            client, endpoint, _, _ = _client(Path(directory), "receiver")
            peer = Identity.create("peer")
            self.assertTrue(self._probe(client, endpoint, peer))

    def test_presence_response_must_match_sender_target_and_nonce(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            peer = Identity.create("peer")
            impostor = Identity.create("impostor")
            with patch("educhat.client.PRESENCE_TIMEOUT_MS", 20):
                client, endpoint, _, _ = _client(root, "receiver-a")
                self.assertFalse(self._probe(client, endpoint, peer, signer=impostor))

                client, endpoint, _, _ = _client(root, "receiver-b")
                self.assertFalse(self._probe(client, endpoint, peer, target_id=client.public_id))

                client, endpoint, _, _ = _client(root, "receiver-c")
                self.assertFalse(self._probe(client, endpoint, peer, nonce=str(uuid.uuid4())))

    def test_missing_presence_response_leaves_no_dm_payload(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            client, endpoint, _, _ = _client(Path(directory), "receiver")
            peer = Identity.create("peer")
            endpoint.on_send = None
            with patch("educhat.client.PRESENCE_TIMEOUT_MS", 20):
                self.assertFalse(client._send_presence(peer.public_id, PEER_SOURCE))
            self.assertEqual(
                [packet for _, _, packet in endpoint.sent if packet.get("message_type") == "dm-message"],
                [],
            )


class DMTests(unittest.TestCase):
    def test_dm_message_before_accept_is_dropped(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            client, _, peer, _ = _client(Path(directory), "receiver")
            packet = _device(
                peer,
                "dm-message",
                {
                    "target_id": client.public_id,
                    "encryption_key": peer.encryption_public_b64,
                    "nonce": crypto.b64encode(crypto.random_nonce()),
                    "ciphertext": crypto.b64encode(b"ciphertext"),
                    "display_name": peer.display_name,
                },
                seq=1,
            )
            _deliver(client, packet)
            self.assertEqual(client.messages(dm_conversation_id(peer.public_id)), [])

    def test_dm_response_with_wrong_request_id_is_ignored(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            client, _, peer, _ = _client(Path(directory), "sender")
            client.store.upsert_dm_conversation(peer.public_id, state="requested", requestId="request-1")
            response = _device(
                peer,
                "dm-response",
                {
                    "target_id": client.public_id,
                    "encryption_key": peer.encryption_public_b64,
                    "nonce": crypto.b64encode(crypto.random_nonce()),
                    "ciphertext": crypto.b64encode(b"ciphertext"),
                    "request_message_id": "request-2",
                    "accepted": True,
                },
                seq=1,
            )
            _deliver(client, response)
            conversation = client.store.conversation_for_peer(peer.public_id)
            self.assertIsNotNone(conversation)
            assert conversation is not None
            self.assertEqual(conversation["state"], "requested")

    def test_dm_packet_with_wrong_target_is_dropped(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            client, _, peer, _ = _client(Path(directory), "receiver")
            client.store.upsert_dm_conversation(peer.public_id, state="active")
            packet = _device(
                peer,
                "dm-message",
                {
                    "target_id": Identity.create("other").public_id,
                    "encryption_key": peer.encryption_public_b64,
                    "nonce": crypto.b64encode(crypto.random_nonce()),
                    "ciphertext": crypto.b64encode(b"ciphertext"),
                    "display_name": peer.display_name,
                },
                seq=1,
            )
            _deliver(client, packet)
            self.assertEqual(client.messages(dm_conversation_id(peer.public_id)), [])

    def test_dm_ack_needs_matching_recipient_and_message_id(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            client, _, peer, _ = _client(Path(directory), "sender")
            client.store.upsert_dm_conversation(peer.public_id, state="active")
            message = {
                "id": "outgoing-1",
                "conversationId": dm_conversation_id(peer.public_id),
                "senderId": client.public_id,
                "senderName": client.display_name,
                "content": "hello",
                "timestampMs": 1,
                "senderSeq": 1,
                "direction": "out",
                "state": "sent",
                "isOutgoing": True,
            }
            client.store.add_message(message)

            bad_target = _device(
                peer,
                "dm-ack",
                {"target_id": Identity.create("other").public_id, "ack_message_id": "outgoing-1"},
                seq=1,
            )
            _deliver(client, bad_target)
            bad_id = _device(
                peer,
                "dm-ack",
                {"target_id": client.public_id, "ack_message_id": "unknown"},
                seq=2,
            )
            _deliver(client, bad_id)
            stored = client.store.message_by_id("outgoing-1")
            assert stored is not None
            self.assertEqual(stored["state"], "sent")

    def test_late_ack_marks_failed_message_delivered(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            client, _, peer, _ = _client(Path(directory), "sender")
            client.store.upsert_dm_conversation(peer.public_id, state="active")
            message = {
                "id": "late-1",
                "conversationId": dm_conversation_id(peer.public_id),
                "senderId": client.public_id,
                "senderName": client.display_name,
                "content": "hello",
                "timestampMs": 1,
                "senderSeq": 1,
                "direction": "out",
                "state": "failed",
                "isOutgoing": True,
            }
            client.store.add_message(message)
            ack = _device(
                peer,
                "dm-ack",
                {"target_id": client.public_id, "ack_message_id": "late-1"},
                seq=1,
            )
            _deliver(client, ack)
            stored = client.store.message_by_id("late-1")
            assert stored is not None
            self.assertEqual(stored["state"], "delivered")

    def test_sender_refuses_oversized_dm_packet(self) -> None:
        packet = _device(
            Identity.create("sender"),
            "dm-message",
            {"target_id": "target", "display_name": "x" * 2000},
            seq=1,
        )
        with self.assertRaises(Exception):
            encode_packet(packet, DM_PACKET_MAX)

    def test_oversized_dm_text_is_rejected_before_send(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            client, endpoint, peer, _ = _client(Path(directory), "sender")
            client.store.upsert_dm_conversation(peer.public_id, state="active")
            client._resolve_peer_address = lambda _peer_id: (  # type: ignore[method-assign]
                {"encryptionKey": peer.encryption_public_b64},
                PEER_SOURCE,
            )
            with self.assertRaises(Exception):
                client.send_dm_message(peer.public_id, "x" * (384 + 1))
            self.assertEqual(endpoint.sent, [])

    def test_file_offer_from_non_active_peer_is_dropped(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            client, endpoint, peer, _ = _client(Path(directory), "receiver")
            offer = _device(
                peer,
                "file-offer",
                {
                    "target_id": client.public_id,
                    "file_id": str(uuid.uuid4()),
                    "name": "notes.txt",
                    "size": 4,
                    "mime": "text/plain",
                    "sha256": "0" * 64,
                    "expires_at_ms": 1_000_000_000_000,
                },
                seq=1,
            )
            _deliver(client, offer)
            self.assertEqual(endpoint.sent, [])
            self.assertEqual(client._file_offers, {})


class TrackerResetTests(unittest.TestCase):
    def test_signed_reset_clears_map_and_reconnects_once(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            client, _, _, tracker = _client(Path(directory), "device")
            client.role = "supernode"
            client.local_supernode = {"public_id": client.public_id, "address": "10.7.42.6:5001"}
            client._map_entries["10.7.42.0"] = {
                "public_id": client.public_id,
                "address": "10.7.42.6:5001",
            }
            reconnected = threading.Event()
            client.reconnect = lambda: reconnected.set()  # type: ignore[method-assign]

            class ImmediateEvent:
                def wait(self, timeout: float | None = None) -> bool:
                    return False

            client._connect_stop = ImmediateEvent()  # type: ignore[assignment]
            reset = build_tracker_packet(
                signing_key=tracker.private,
                public_id=crypto.b64encode(tracker.public),
                message_type="tracker-reset",
                fields={"reset_id": str(uuid.uuid4()), "tracker_boot_id": 2},
            )
            _deliver(client, reset, TRACKER_SOURCE)

            self.assertTrue(reconnected.wait(1))
            self.assertEqual(client.tracker_boot_id, 2)
            self.assertEqual(client._map_entries, {})
            self.assertIsNone(client.local_supernode)

    def test_supernode_relays_reset_bytes_unchanged(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            client, endpoint, _, tracker = _client(Path(directory), "supernode", role="supernode")
            other = Identity.create("peer-supernode")
            client._map_entries["10.7.42.0"] = {
                "public_id": other.public_id,
                "address": "10.7.42.9:5001",
            }
            reset = build_tracker_packet(
                signing_key=tracker.private,
                public_id=crypto.b64encode(tracker.public),
                message_type="tracker-reset",
                fields={"reset_id": str(uuid.uuid4()), "tracker_boot_id": 2},
            )
            payload = dump_bytes(reset)
            _deliver(client, reset, TRACKER_SOURCE)

            self.assertIn(payload, endpoint.broadcasts)
            forwarded = [(data, address) for data, address, _ in endpoint.sent if data == payload]
            self.assertIn((payload, ("10.7.42.9", 5001)), forwarded)


class TrackerStateBehaviorTests(unittest.TestCase):
    def _state(self, **kwargs: Any) -> TrackerState:
        keypair = crypto.generate_signing_keypair()
        return TrackerState(keypair.private, crypto.b64encode(keypair.public), **kwargs)

    def test_confirm_with_wrong_public_id_or_expired_challenge_is_rejected(self) -> None:
        state = self._state()
        owner = Identity.create("owner")
        impostor = Identity.create("impostor")
        nonce = str(uuid.uuid4())
        request = _device(owner, "connection-request", seq=1, request_nonce=nonce)
        challenge = state.register_request(request, PEER_SOURCE)
        wrong_owner = _device(
            impostor,
            "connection-confirm",
            {
                "challenge": challenge["challenge"],
                "encryption_key": impostor.encryption_public_b64,
                "subnet": "10.7.42.0",
                "prefix": 24,
                "listen_port": 5001,
            },
            seq=2,
            request_nonce=nonce,
        )
        with self.assertRaises(TrackerError):
            state.register_confirm(wrong_owner, PEER_SOURCE)

        now = [0.0]
        expired_state = self._state(clock=lambda: now[0])
        challenge = expired_state.register_request(request, PEER_SOURCE)
        expired = _device(
            owner,
            "connection-confirm",
            {
                "challenge": challenge["challenge"],
                "encryption_key": owner.encryption_public_b64,
                "subnet": "10.7.42.0",
                "prefix": 24,
                "listen_port": 5001,
            },
            seq=2,
            request_nonce=nonce,
        )
        now[0] = 11.0
        with self.assertRaises(TrackerError):
            expired_state.register_confirm(expired, PEER_SOURCE)

    def test_rebooted_tracker_has_empty_registry(self) -> None:
        keypair = crypto.generate_signing_keypair()
        public_id = crypto.b64encode(keypair.public)
        state = TrackerState(keypair.private, public_id)
        device = Identity.create("device")
        _register(state, device, PEER_SOURCE, subnet="10.7.42.0")

        rebooted = TrackerState(keypair.private, public_id, boot_id=state.boot_id)
        lookup = _device(
            Identity.create("querier"),
            "lookup-request",
            {"target_id": device.public_id},
            seq=1,
            request_nonce=str(uuid.uuid4()),
        )
        response = rebooted.lookup(lookup, PEER_SOURCE)
        self.assertFalse(response["found"])

    def test_check_requires_current_supernode(self) -> None:
        state = self._state()
        supernode = Identity.create("supernode")
        user = Identity.create("user")
        _register(state, supernode, PEER_SOURCE, subnet="10.7.42.0")
        _register(state, user, ("10.7.42.7", 5001), subnet="10.7.42.0")
        check = _device(
            user,
            "supernode-check",
            {"supernode_id": user.public_id, "reason": "relay-timeout"},
            seq=2,
            request_nonce=str(uuid.uuid4()),
        )
        with self.assertRaises(TrackerError):
            state.check_precheck(check, ("10.7.42.7", 5001))

    def test_map_epoch_increases_for_each_new_subnet(self) -> None:
        state = self._state()
        first = _register(state, Identity.create("first"), PEER_SOURCE, subnet="10.7.42.0")
        second = _register(state, Identity.create("second"), ("10.7.43.5", 5001), subnet="10.7.43.0")
        self.assertGreater(second["map_epoch"], first["map_epoch"])

    def test_supernode_survives_eviction_and_arena_full(self) -> None:
        state = self._state(capacity=2)
        supernode = Identity.create("supernode")
        user = Identity.create("user")
        _register(state, supernode, ("10.7.42.5", 5001), subnet="10.7.42.0")
        _register(state, user, ("10.7.42.7", 5001), subnet="10.7.42.0")
        state.records[user.public_id].last_contact_ms = 0

        third = Identity.create("third")
        _register(state, third, ("10.7.44.5", 5001), subnet="10.7.44.0")
        self.assertIn(supernode.public_id, state.records)
        self.assertNotIn(user.public_id, state.records)
        self.assertIn(third.public_id, state.records)

        fourth = Identity.create("fourth")
        source = ("10.7.45.5", 5001)
        nonce = str(uuid.uuid4())
        request = _device(fourth, "connection-request", seq=1, request_nonce=nonce)
        challenge = state.register_request(request, source)
        confirm = _device(
            fourth,
            "connection-confirm",
            {
                "challenge": challenge["challenge"],
                "encryption_key": fourth.encryption_public_b64,
                "subnet": "10.7.45.0",
                "prefix": 24,
                "listen_port": 5001,
            },
            seq=2,
            request_nonce=nonce,
        )
        response, _ = state.register_confirm(confirm, source)
        self.assertEqual(response["message_type"], "registry-full")
        self.assertEqual(response["reason"], "arena-full")
        self.assertGreater(response["retry_after_ms"], 0)
        self.assertNotIn(fourth.public_id, state.records)

    def test_subnet_limit_is_reported_separately(self) -> None:
        state = self._state(max_subnets=1)
        _register(state, Identity.create("first"), PEER_SOURCE, subnet="10.7.42.0")
        second = Identity.create("second")
        source = ("10.7.43.5", 5001)
        nonce = str(uuid.uuid4())
        request = _device(second, "connection-request", seq=1, request_nonce=nonce)
        challenge = state.register_request(request, source)
        confirm = _device(
            second,
            "connection-confirm",
            {
                "challenge": challenge["challenge"],
                "encryption_key": second.encryption_public_b64,
                "subnet": "10.7.43.0",
                "prefix": 24,
                "listen_port": 5001,
            },
            seq=2,
            request_nonce=nonce,
        )
        response, _ = state.register_confirm(confirm, source)
        self.assertEqual(response["message_type"], "registry-full")
        self.assertEqual(response["reason"], "subnet-limit")
        self.assertGreater(response["retry_after_ms"], 0)

    def test_supernode_offer_and_accept_promote_a_candidate(self) -> None:
        state = self._state()
        supernode = Identity.create("supernode")
        candidate = Identity.create("candidate")
        _register(state, supernode, PEER_SOURCE, subnet="10.7.42.0")
        _register(state, candidate, ("10.7.42.7", 5001), subnet="10.7.42.0")
        election = state.begin_election("10.7.42.0", supernode.public_id)
        self.assertNotIn(supernode.public_id, election.candidates)
        self.assertEqual(election.candidates, [candidate.public_id])
        election.offer_nonce = str(uuid.uuid4())
        election.offer_candidate = candidate.public_id

        offer = build_tracker_packet(
            signing_key=state.signing_key,
            public_id=state.public_id,
            message_type="supernode-offer",
            fields={"subnet": "10.7.42.0", "map_epoch": election.map_epoch, "tracker_boot_id": state.boot_id},
            request_nonce=election.offer_nonce,
        )
        self.assertEqual(offer["request_nonce"], election.offer_nonce)
        accept = _device(
            candidate,
            "supernode-accept",
            {"subnet": "10.7.42.0", "map_epoch": election.map_epoch},
            seq=2,
            request_nonce=election.offer_nonce,
        )
        state.accept_candidate(accept, ("10.7.42.7", 5001))
        self.assertTrue(state.records[candidate.public_id].is_supernode)
        self.assertFalse(state.records[supernode.public_id].is_supernode)
        self.assertEqual(state.subnet_map["10.7.42.0"], candidate.public_id)

    def test_map_request_returns_signed_chunks(self) -> None:
        state = self._state()
        identities: list[Identity] = []
        for index in range(7):
            identity = Identity.create(f"sn-{index}")
            identities.append(identity)
            _register(state, identity, (f"10.7.{index + 1}.5", 5001), subnet=f"10.7.{index + 1}.0")
        request = _device(
            identities[0],
            "map-request",
            seq=2,
            request_nonce=str(uuid.uuid4()),
        )
        updates = state.map_request(request, ("10.7.1.5", 5001))
        self.assertEqual(len(updates), 2)
        self.assertEqual({packet["chunk_index"] for packet in updates}, {0, 1})
        self.assertEqual(len({packet["update_id"] for packet in updates}), 1)
        for packet in updates:
            self.assertEqual(packet["chunk_count"], 2)
            self.assertTrue(crypto.verify(
                crypto.decode_key(packet["public_id"]),
                dump_bytes({key: value for key, value in packet.items() if key != "signature"}),
                crypto.b64decode(packet["signature"]),
            ))


if __name__ == "__main__":
    unittest.main()
