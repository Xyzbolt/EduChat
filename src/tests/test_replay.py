"""Replay window and seen-message window tests."""

from __future__ import annotations

import unittest

from educhat.replay import ReplayTracker, SeenWindow, SequenceWindow


class SequenceWindowTests(unittest.TestCase):
    def test_first_packet_is_accepted(self) -> None:
        window = SequenceWindow()
        self.assertTrue(window.accept(1))

    def test_duplicate_seq_is_dropped(self) -> None:
        window = SequenceWindow()
        self.assertTrue(window.accept(5))
        self.assertFalse(window.accept(5))

    def test_out_of_order_inside_window_is_accepted_once(self) -> None:
        window = SequenceWindow()
        self.assertTrue(window.accept(10))
        self.assertTrue(window.accept(7))
        self.assertFalse(window.accept(7))

    def test_older_than_window_is_dropped(self) -> None:
        window = SequenceWindow(size=8)
        self.assertTrue(window.accept(100))
        self.assertFalse(window.accept(100 - 8))

    def test_above_highest_is_accepted(self) -> None:
        window = SequenceWindow(size=8)
        self.assertTrue(window.accept(10))
        self.assertTrue(window.accept(1000))
        self.assertEqual(window.highest, 1000)


class ReplayTrackerTests(unittest.TestCase):
    def test_persists_highest_per_sender(self) -> None:
        stored: dict[str, int] = {}
        tracker = ReplayTracker(
            highest_provider=stored.get,
            highest_recorder=lambda sender, highest: stored.__setitem__(sender, highest),
        )
        self.assertTrue(tracker.accept("alice", 1))
        self.assertTrue(tracker.accept("alice", 2))
        self.assertEqual(stored["alice"], 2)

        rebuilt = ReplayTracker(
            highest_provider=stored.get,
            highest_recorder=lambda sender, highest: stored.__setitem__(sender, highest),
        )
        self.assertFalse(rebuilt.accept("alice", 2))


class SeenWindowTests(unittest.TestCase):
    def test_duplicate_is_rejected(self) -> None:
        window = SeenWindow(capacity=3)
        self.assertTrue(window.add("a"))
        self.assertFalse(window.add("a"))

    def test_oldest_is_evicted(self) -> None:
        window = SeenWindow(capacity=2)
        self.assertTrue(window.add("a"))
        self.assertTrue(window.add("b"))
        self.assertTrue(window.add("c"))
        self.assertNotIn("a", window)
        self.assertIn("c", window)


if __name__ == "__main__":
    unittest.main()
