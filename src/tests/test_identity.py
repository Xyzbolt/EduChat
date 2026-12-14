"""Identity persistence and send-sequence tests."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from educhat.identity import IdentityStore


class IdentityStoreTests(unittest.TestCase):
    def test_create_starts_at_sequence_one(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            store = IdentityStore(Path(directory) / "identity.json")
            identity = store.create("Amina")
            self.assertEqual(identity.seq, 1)
            self.assertEqual(identity.display_name, "Amina")

    def test_next_sequence_is_persisted_before_send(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "identity.json"
            store = IdentityStore(path)
            identity = store.create("Amina")
            self.assertEqual(identity.next_seq(), 1)
            store.save(identity)
            self.assertEqual(store.load().seq, 2)

    def test_identity_survives_a_restart(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "identity.json"
            identity = IdentityStore(path).create("Amina")
            reloaded = IdentityStore(path).load()
            self.assertIsNotNone(reloaded)
            self.assertEqual(reloaded.public_id, identity.public_id)
            self.assertEqual(reloaded.signing_private, identity.signing_private)
            self.assertEqual(reloaded.encryption_private, identity.encryption_private)

    def test_zero_sequence_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "identity.json"
            store = IdentityStore(path)
            identity = store.create("Amina")
            data = identity.to_dict()
            data["seq"] = 0
            path.write_text(json.dumps(data), encoding="utf-8")
            self.assertIsNone(store.load())


if __name__ == "__main__":
    unittest.main()
