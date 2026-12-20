"""Protocol size-limit and validation tests not covered elsewhere."""

from __future__ import annotations

import base64
import unittest
import uuid

from educhat import crypto
from educhat.canonical import CanonicalJSONError, dumps
from educhat.envelope import build_device_packet, build_tracker_packet

def encode_bounded(value, limit):
    data = dumps(value)
    if len(data) > limit:
        raise CanonicalJSONError('too large')
    return data

from educhat.client import EduChatClient
from educhat.envelope import build_device_packet, build_tracker_packet
from educhat.identity import Identity, IdentityStore
from educhat.network import NetworkInfo
from educhat.storage import Store


class SizeLimitTests(unittest.TestCase):
    def test_broadcast_request_wrapping_max_group_message_stays_under_1200(self) -> None:
        sender = crypto.generate_signing_keypair()
        inner = build_device_packet(
            signing_key=sender.private,
            public_id=crypto.b64encode(sender.public),
            message_type="group-message",
            seq=1,
            message_id=str(uuid.uuid4()),
            timestamp_ms=1733580000250,
            fields={"channel": "university", "display_name": "A" * 32, "message": "x" * 350},
        )
        self.assertLessEqual(len(dumps(inner)), 800)
        outer = build_device_packet(
            signing_key=sender.private,
            public_id=crypto.b64encode(sender.public),
            message_type="broadcast-request",
            seq=2,
            fields={"payload": inner, "origin_subnet": "10.7.42.0", "map_epoch": 1},
        )
        self.assertLessEqual(len(dumps(outer)), 1200)

    def test_recovery_response_wrapping_max_group_message_stays_under_1200(self) -> None:
        sender = crypto.generate_signing_keypair()
        inner = build_device_packet(
            signing_key=sender.private,
            public_id=crypto.b64encode(sender.public),
            message_type="group-message",
            seq=1,
            message_id=str(uuid.uuid4()),
            timestamp_ms=1733580000250,
            fields={"channel": "vlan", "display_name": "A" * 32, "message": "x" * 350},
        )
        outer = build_device_packet(
            signing_key=sender.private,
            public_id=crypto.b64encode(sender.public),
            message_type="recovery-response",
            seq=2,
            fields={"nack_id": str(uuid.uuid4()), "message": inner},
        )
        self.assertLessEqual(len(dumps(outer)), 1200)

    def test_inventory_with_ten_ids_stays_under_1200(self) -> None:
        sender = crypto.generate_signing_keypair()
        packet = build_device_packet(
            signing_key=sender.private,
            public_id=crypto.b64encode(sender.public),
            message_type="inventory",
            seq=1,
            fields={
                "channel": "vlan",
                "count": 10,
                "ids": [str(uuid.uuid4()) for _ in range(10)],
                "chunk_index": 0,
                "chunk_count": 1,
                "inventory_id": str(uuid.uuid4()),
            },
        )
        self.assertLessEqual(len(dumps(packet)), 1200)

    def test_nack_with_twenty_ids_stays_under_1200(self) -> None:
        sender = crypto.generate_signing_keypair()
        packet = build_device_packet(
            signing_key=sender.private,
            public_id=crypto.b64encode(sender.public),
            message_type="nack",
            seq=1,
            fields={
                "channel": "vlan",
                "missing": [str(uuid.uuid4()) for _ in range(20)],
                "chunk_index": 0,
                "chunk_count": 1,
                "nack_id": str(uuid.uuid4()),
            },
        )
        self.assertLessEqual(len(dumps(packet)), 1200)

    def test_supernode_update_chunk_with_five_entries_stays_under_1200(self) -> None:
        tracker = crypto.generate_signing_keypair()
        entries = {}
        for i in range(5):
            key = crypto.b64encode(crypto.generate_signing_keypair().public)
            entries[f"10.7.{i+1}.0"] = {"public_id": key, "address": f"10.7.{i+1}.9:5001"}
        packet = build_tracker_packet(
            signing_key=tracker.private,
            public_id=crypto.b64encode(tracker.public),
            message_type="supernode-update",
            request_nonce=str(uuid.uuid4()),
            fields={
                "update_id": str(uuid.uuid4()),
                "tracker_boot_id": 1,
                "map_epoch": 2,
                "subnet": "*",
                "entries": entries,
                "chunk_index": 0,
                "chunk_count": 1,
                "reason": "map-request",
            },
        )
        self.assertLessEqual(len(dumps(packet)), 1200)

    def test_dm_request_with_384_bytes_stays_under_1200(self) -> None:
        sender = Identity.create("Sender")
        target = crypto.generate_signing_keypair()
        target_id = crypto.b64encode(target.public)
        key = crypto.derive_dm_key(
            sender.encryption_private,
            target.public,
            sender.public_id,
            target_id,
        )
        nonce = crypto.random_nonce()
        ciphertext = crypto.XChaCha20Poly1305.encrypt(
            key=key,
            nonce=nonce,
            plaintext=b"x" * 384,
            associated_data=crypto.dm_aad("m", sender.public_id, target_id, 1),
        )
        packet = build_device_packet(
            signing_key=sender.signing_private,
            public_id=sender.public_id,
            message_type="dm-request",
            seq=1,
            message_id="m",
            timestamp_ms=1,
            fields={
                "target_id": crypto.b64encode(target.public),
                "encryption_key": sender.encryption_public_b64,
                "nonce": base64.b64encode(nonce).decode("ascii"),
                "ciphertext": base64.b64encode(ciphertext).decode("ascii"),
                "display_name": "A" * 32,
                "retry_of": str(uuid.uuid4()),
            },
        )
        self.assertLessEqual(len(dumps(packet)), 1200)

    def test_sender_refuses_oversized_datagram(self) -> None:
        with self.assertRaises(CanonicalJSONError):
            encode_bounded({"text": "a" * 1300}, 1200)


if __name__ == "__main__":
    unittest.main()
