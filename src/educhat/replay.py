"""Replay protection: a 64-packet sequence window and a seen-message window."""

from __future__ import annotations

from collections import deque
from collections.abc import Callable

from .constants import SEEN_WINDOW, SEQ_WINDOW


class SequenceWindow:
    """Sliding window over a sender's uint32 sequence numbers.

    Bit 0 represents ``highest``; bit ``n`` represents ``highest - n``.
    """

    def __init__(self, size: int = SEQ_WINDOW, highest: int = 0, seen_highest: bool = False) -> None:
        if size <= 0 or size > 64:
            raise ValueError("window size must be between 1 and 64")
        self.size = size
        self.highest = highest
        self.bitmap = 1 if highest and seen_highest else 0
        self._mask = (1 << size) - 1

    def accept(self, seq: int) -> bool:
        if isinstance(seq, bool) or not isinstance(seq, int):
            return False
        if seq < 1 or seq > 0xFFFFFFFF:
            return False

        if self.highest == 0:
            self.highest = seq
            self.bitmap = 1
            return True

        if seq > self.highest:
            shift = seq - self.highest
            if shift >= self.size:
                self.bitmap = 1
            else:
                self.bitmap = ((self.bitmap << shift) | 1) & self._mask
            self.highest = seq
            return True

        offset = self.highest - seq
        if offset >= self.size:
            return False
        bit = 1 << offset
        if self.bitmap & bit:
            return False
        self.bitmap |= bit
        return True


class ReplayTracker:
    """Per-sender sequence windows, backed by persisted highest values."""

    def __init__(
        self,
        size: int = SEQ_WINDOW,
        highest_provider: Callable[[str], int] | None = None,
        highest_recorder: Callable[[str, int], None] | None = None,
    ) -> None:
        self.size = size
        self._windows: dict[str, SequenceWindow] = {}
        self._highest_provider = highest_provider
        self._highest_recorder = highest_recorder

    def _stored_highest(self, sender_id: str) -> int:
        if self._highest_provider is None:
            return 0
        value = self._highest_provider(sender_id)
        if isinstance(value, bool) or not isinstance(value, int) or value < 0:
            return 0
        return min(value, 0xFFFFFFFF)

    def accept(self, sender_id: str, seq: int) -> bool:
        window = self._windows.get(sender_id)
        if window is None:
            highest = self._stored_highest(sender_id)
            window = SequenceWindow(self.size, highest=highest, seen_highest=highest > 0)
            self._windows[sender_id] = window
        accepted = window.accept(seq)
        if accepted and self._highest_recorder is not None:
            self._highest_recorder(sender_id, window.highest)
        return accepted

    def highest(self, sender_id: str) -> int:
        window = self._windows.get(sender_id)
        if window is not None:
            return window.highest
        return self._stored_highest(sender_id)

    def reset(self) -> None:
        self._windows.clear()


class SeenWindow:
    """Bounded set of message IDs, evicting the oldest ID first."""

    def __init__(self, capacity: int = SEEN_WINDOW, initial: list[str] | None = None) -> None:
        if capacity <= 0:
            raise ValueError("capacity must be positive")
        self.capacity = capacity
        self._order: deque[str] = deque()
        self._ids: set[str] = set()
        for message_id in initial or []:
            self.add(message_id)

    def __contains__(self, message_id: object) -> bool:
        return message_id in self._ids

    def __len__(self) -> int:
        return len(self._ids)

    def add(self, message_id: str) -> bool:
        """Add an ID; return True when it was new."""
        if not isinstance(message_id, str) or not message_id:
            return False
        if message_id in self._ids:
            return False
        if len(self._order) >= self.capacity:
            oldest = self._order.popleft()
            self._ids.discard(oldest)
        self._order.append(message_id)
        self._ids.add(message_id)
        return True

    def snapshot(self) -> list[str]:
        return list(self._order)
