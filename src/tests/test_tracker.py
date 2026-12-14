"""Tracker registration, lookup, and subnet-validation tests."""

from __future__ import annotations

import unittest
import uuid

from educhat import crypto
from educhat.envelope import build_device_packet, verify_tracker_packet
from educhat.identity import Identity
from educhat.tracker import (
    TrackerError,
    TrackerState,
    validate_subnet_claim,
)

TRACKER_IP = "10.7.42.1"
DEVICE_IP = "10.7.42.5"
SUBNET = "10.7.42.0"
PREFIX = 24
SOURCE = (DEVICE_IP, 5001)


def _nonce() -> str:
    return str(uuid.uuid4())


def _register(
    state: TrackerState,
    identity: Identity,
    *,
    source: tuple[str, int] = SOURCE,
    seq: int = 1,
    subnet: str = SUBNET,
    prefix: int = PREFIX,
) -> tuple[dict, list[dict], dict]:
    nonce = _nonce()
    request = build_device_packet(
        signing_key=identity.signing_private,
        public_id=identity.public_id,
        message_type="connection-request",
        seq=seq,
        request_nonce=nonce,
    )
    challenge = state.register_request(request, source)
    confirm = build_device_packet(
        signing_key=identity.signing_private,
        public_id=identity.public_id,
        message_type="connection-confirm",
        seq=seq + 1,
        request_nonce=nonce,
        fields={
            "challenge": challenge["challenge"],
            "encryption_key": identity.encryption_public_b64,
            "subnet": subnet,
            "prefix": prefix,
            "listen_port": source[1],
        },
    )
    response, updates = state.register_confirm(confirm, source)
    return response, updates, confirm


class TrackerRegistrationTests(unittest.TestCase):
    def setUp(self) -> None:
        tracker_keys = crypto.generate_signing_keypair()
        self.tracker_id = crypto.b64encode(tracker_keys.public)
        self.state = TrackerState(tracker_keys.private, self.tracker_id)
        self.identity = Identity.create("Amina")
        self.identity.next_seq()

    def test_first_device_in_a_subnet_becomes_supernode(self) -> None:
        response, updates, _confirm = _register(self.state, self.identity)
        self.assertTrue(verify_tracker_packet(response, self.tracker_id))
        self.assertEqual(response["role"], "supernode")
        self.assertEqual(response["subnet"], SUBNET)
        self.assertIsNotNone(response["local_supernode"])
        self.assertGreaterEqual(len(updates), 1)

    def test_second_device_gets_user_role(self) -> None:
        _register(self.state, self.identity)
        other = Identity.create("Bilal")
        other.next_seq()
        response, _updates, _confirm = _register(
            self.state, other, source=("10.7.42.6", 5001), seq=1
        )
        self.assertEqual(response["role"], "user")
        self.assertEqual(
            response["local_supernode"]["public_id"], self.identity.public_id
        )

    def test_identical_confirm_returns_cached_response(self) -> None:
        nonce = _nonce()
        request = build_device_packet(
            signing_key=self.identity.signing_private,
            public_id=self.identity.public_id,
            message_type="connection-request",
            seq=1,
            request_nonce=nonce,
        )
        challenge = self.state.register_request(request, SOURCE)
        confirm = build_device_packet(
            signing_key=self.identity.signing_private,
            public_id=self.identity.public_id,
            message_type="connection-confirm",
            seq=2,
            request_nonce=nonce,
            fields={
                "challenge": challenge["challenge"],
                "encryption_key": self.identity.encryption_public_b64,
                "subnet": SUBNET,
                "prefix": PREFIX,
                "listen_port": 5001,
            },
        )
        first, _ = self.state.register_confirm(confirm, SOURCE)
        second, _ = self.state.register_confirm(confirm, SOURCE)
        self.assertEqual(first["message_id"], second["message_id"])

    def test_different_confirm_cannot_reuse_a_challenge(self) -> None:
        nonce = _nonce()
        request = build_device_packet(
            signing_key=self.identity.signing_private,
            public_id=self.identity.public_id,
            message_type="connection-request",
            seq=1,
            request_nonce=nonce,
        )
        challenge = self.state.register_request(request, SOURCE)
        confirm = build_device_packet(
            signing_key=self.identity.signing_private,
            public_id=self.identity.public_id,
            message_type="connection-confirm",
            seq=2,
            request_nonce=nonce,
            fields={
                "challenge": challenge["challenge"],
                "encryption_key": self.identity.encryption_public_b64,
                "subnet": SUBNET,
                "prefix": PREFIX,
                "listen_port": 5001,
            },
        )
        self.state.register_confirm(confirm, SOURCE)
        different = build_device_packet(
            signing_key=self.identity.signing_private,
            public_id=self.identity.public_id,
            message_type="connection-confirm",
            seq=3,
            request_nonce=nonce,
            fields={
                "challenge": challenge["challenge"],
                "encryption_key": self.identity.encryption_public_b64,
                "subnet": SUBNET,
                "prefix": PREFIX,
                "listen_port": 5001,
            },
        )
        with self.assertRaises(TrackerError):
            self.state.register_confirm(different, SOURCE)

    def test_registration_seq_must_increase(self) -> None:
        _register(self.state, self.identity, seq=1)
        nonce = _nonce()
        request = build_device_packet(
            signing_key=self.identity.signing_private,
            public_id=self.identity.public_id,
            message_type="connection-request",
            seq=2,
            request_nonce=nonce,
        )
        challenge = self.state.register_request(request, SOURCE)
        confirm = build_device_packet(
            signing_key=self.identity.signing_private,
            public_id=self.identity.public_id,
            message_type="connection-confirm",
            seq=2,
            request_nonce=nonce,
            fields={
                "challenge": challenge["challenge"],
                "encryption_key": self.identity.encryption_public_b64,
                "subnet": SUBNET,
                "prefix": PREFIX,
                "listen_port": 5001,
            },
        )
        with self.assertRaises(TrackerError):
            self.state.register_confirm(confirm, SOURCE)

    def test_lookup_returns_registered_device(self) -> None:
        _register(self.state, self.identity)
        other = Identity.create("Bilal")
        other.next_seq()
        request = build_device_packet(
            signing_key=other.signing_private,
            public_id=other.public_id,
            message_type="lookup-request",
            seq=1,
            request_nonce=_nonce(),
            fields={"target_id": self.identity.public_id},
        )
        response = self.state.lookup(request, ("10.7.42.6", 5001))
        self.assertTrue(response["found"])
        self.assertEqual(response["target_id"], self.identity.public_id)
        self.assertEqual(response["address"], f"{DEVICE_IP}:5001")
        self.assertTrue(verify_tracker_packet(response, self.tracker_id))

    def test_lookup_miss(self) -> None:
        request = build_device_packet(
            signing_key=self.identity.signing_private,
            public_id=self.identity.public_id,
            message_type="lookup-request",
            seq=1,
            request_nonce=_nonce(),
            fields={"target_id": crypto.b64encode(b"\x01" * 32)},
        )
        response = self.state.lookup(request, SOURCE)
        self.assertFalse(response["found"])


class SubnetValidationTests(unittest.TestCase):
    def test_accepts_a_normal_private_subnet(self) -> None:
        network = validate_subnet_claim(DEVICE_IP, SUBNET, PREFIX)
        self.assertEqual(str(network), "10.7.42.0/24")

    def test_rejects_small_prefix(self) -> None:
        with self.assertRaises(TrackerError):
            validate_subnet_claim(DEVICE_IP, SUBNET, 7)

    def test_rejects_large_prefix(self) -> None:
        with self.assertRaises(TrackerError):
            validate_subnet_claim(DEVICE_IP, SUBNET, 31)

    def test_rejects_host_bits(self) -> None:
        with self.assertRaises(TrackerError):
            validate_subnet_claim("10.7.42.5", "10.7.42.5", PREFIX)

    def test_rejects_source_outside_subnet(self) -> None:
        with self.assertRaises(TrackerError):
            validate_subnet_claim("10.7.43.5", SUBNET, PREFIX)

    def test_rejects_loopback_and_link_local_sources(self) -> None:
        for source, subnet in (("127.0.0.1", "127.0.0.0"), ("169.254.1.2", "169.254.0.0")):
            with self.subTest(source=source):
                with self.assertRaises(TrackerError):
                    validate_subnet_claim(source, subnet, PREFIX)


if __name__ == "__main__":
    unittest.main()
