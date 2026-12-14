"""Local persistence tests."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from educhat.storage import Store


def _message(message_id: str, timestamp: int, conversation: str = "vlan") -> dict:
    return {
        "id": message_id,
        "conversationId": conversation,
        "senderId": "sender",
        "senderName": "Amina",
        "senderSeq": 1,
        "content": "hello",
        "timestampMs": timestamp,
        "channel": conversation,
        "type": "text",
        "state": "delivered",
        "isOutgoing": False,
        "packet": {},
    }


class StoreTests(unittest.TestCase):
    def test_duplicate_message_id_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            store = Store(Path(directory) / "state.json")
            self.assertTrue(store.add_message(_message("one", 1)))
            self.assertFalse(store.add_message(_message("one", 1)))
            self.assertEqual(len(store.messages("vlan")), 1)

    def test_state_survives_a_restart(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "state.json"
            store = Store(path)
            store.add_message(_message("one", 1))
            store.set_replay_highest("sender", 7)
            store.upsert_peer("peer", displayName="Bilal")

            reloaded = Store(path)
            self.assertEqual(len(reloaded.messages("vlan")), 1)
            self.assertEqual(reloaded.replay_highest("sender"), 7)
            self.assertEqual(reloaded.get_peer("peer")["displayName"], "Bilal")
            self.assertTrue(reloaded.has_seen("one"))

    def test_recent_channel_messages_filters_by_time(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            store = Store(Path(directory) / "state.json")
            store.add_message(_message("old", 100))
            store.add_message(_message("new", 200))
            recent = store.recent_channel_messages("vlan", 150, 10)
            self.assertEqual([message["id"] for message in recent], ["new"])


if __name__ == "__main__":
    unittest.main()
