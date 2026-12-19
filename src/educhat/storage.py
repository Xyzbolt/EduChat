"""Durable desktop storage for messages, peers, replay hints, and the map cache.

The Android build uses ISAR. The desktop build keeps the same logical
collections in one atomically written JSON document so it has no database
dependency and remains easy to inspect.
"""

from __future__ import annotations

import json
import os
import threading
from pathlib import Path
from typing import Any, Iterable

from .constants import MESSAGE_RETENTION, SEEN_WINDOW
from .paths import state_path
from .replay import SeenWindow


def dm_conversation_id(peer_id: str) -> str:
    return f"dm:{peer_id}"



class Store:
    def __init__(self, path: str | Path | None = None, seen_capacity: int = SEEN_WINDOW) -> None:
        self.path = Path(path) if path is not None else state_path()
        self.lock = threading.RLock()
        self._seen = SeenWindow(seen_capacity)
        self._state: dict[str, Any] = {
            "messages": {},
            "replay": {},
            "peers": {},
            "map": {},
            "conversations": {},
        }
        self._load()

    def _load(self) -> None:
        if not self.path.exists():
            return
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError):
            return
        if not isinstance(data, dict):
            return
        messages = data.get("messages")
        if isinstance(messages, dict):
            self._state["messages"] = {
                str(conversation): [item for item in items if isinstance(item, dict)]
                for conversation, items in messages.items()
                if isinstance(items, list)
            }
        replay = data.get("replay")
        if isinstance(replay, dict):
            self._state["replay"] = {
                str(sender): value
                for sender, value in replay.items()
                if isinstance(value, int) and not isinstance(value, bool)
            }
        peers = data.get("peers")
        if isinstance(peers, dict):
            self._state["peers"] = {
                str(public_id): value
                for public_id, value in peers.items()
                if isinstance(value, dict)
            }
        map_state = data.get("map")
        if isinstance(map_state, dict):
            self._state["map"] = map_state
        conversations = data.get("conversations")
        if isinstance(conversations, dict):
            self._state["conversations"] = {
                str(conversation): value
                for conversation, value in conversations.items()
                if isinstance(value, dict)
            }
        seen = data.get("seen")
        if isinstance(seen, list):
            self._seen = SeenWindow(self._seen.capacity, [item for item in seen if isinstance(item, str)])

    def save(self) -> None:
        with self.lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            payload = dict(self._state)
            payload["seen"] = self._seen.snapshot()
            temporary = self.path.with_name(self.path.name + ".tmp")
            with open(temporary, "w", encoding="utf-8") as handle:
                json.dump(payload, handle, ensure_ascii=False, separators=(",", ":"))
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temporary, self.path)

    # -- messages ---------------------------------------------------------
    def has_seen(self, message_id: str) -> bool:
        with self.lock:
            return message_id in self._seen

    def mark_seen(self, message_id: str) -> bool:
        with self.lock:
            added = self._seen.add(message_id)
            if added:
                self.save()
            return added

    def add_message(self, message: dict[str, Any]) -> bool:
        message_id = message.get("id")
        conversation_id = message.get("conversationId")
        if not isinstance(message_id, str) or not message_id:
            return False
        if not isinstance(conversation_id, str) or not conversation_id:
            return False
        with self.lock:
            if not self._seen.add(message_id):
                return False
            messages = self._state["messages"].setdefault(conversation_id, [])
            messages.append(message)
            if len(messages) > MESSAGE_RETENTION:
                del messages[: len(messages) - MESSAGE_RETENTION]
            conversation = self._state["conversations"].setdefault(
                conversation_id,
                {
                    "id": conversation_id,
                    "kind": message.get("channel", "vlan"),
                    "peerId": None,
                    "state": "active",
                    "requestId": None,
                    "requestExpiresAtMs": None,
                    "lastMessageAtMs": 0,
                    "unreadCount": 0,
                },
            )
            timestamp = message.get("timestampMs", 0)
            if isinstance(timestamp, int):
                conversation["lastMessageAtMs"] = max(conversation.get("lastMessageAtMs", 0), timestamp)
            self.save()
            return True

    def messages(self, conversation_id: str, limit: int | None = None) -> list[dict[str, Any]]:
        with self.lock:
            items = list(self._state["messages"].get(conversation_id, []))
        if limit is not None:
            return items[-limit:]
        return items

    def recent_channel_messages(
        self, channel: str, after_timestamp_ms: int, limit: int
    ) -> list[dict[str, Any]]:
        with self.lock:
            result: list[dict[str, Any]] = []
            for items in self._state["messages"].values():
                for message in items:
                    if message.get("channel") != channel:
                        continue
                    timestamp = message.get("timestampMs", 0)
                    if not isinstance(timestamp, int) or timestamp < after_timestamp_ms:
                        continue
                    result.append(message)
            result.sort(key=lambda item: item.get("timestampMs", 0))
            return result[-limit:]

    def update_message_state(self, message_id: str, state: str) -> bool:
        with self.lock:
            for items in self._state["messages"].values():
                for message in items:
                    if message.get("id") == message_id:
                        message["state"] = state
                        self.save()
                        return True
            return False

    def conversation_for_peer(self, peer_id: str) -> dict[str, Any] | None:
        return self.conversation(dm_conversation_id(peer_id))

    def upsert_dm_conversation(self, peer_id: str, **fields: Any) -> dict[str, Any]:
        defaults = {"kind": "dm", "peerId": peer_id}
        defaults.update(fields)
        return self.upsert_conversation(dm_conversation_id(peer_id), **defaults)

    def message_by_id(self, message_id: str) -> dict[str, Any] | None:
        with self.lock:
            for items in self._state["messages"].values():
                for message in items:
                    if message.get("id") == message_id:
                        return dict(message)
        return None

    # -- replay -----------------------------------------------------------
    def replay_highest(self, sender_id: str) -> int:
        with self.lock:
            value = self._state["replay"].get(sender_id, 0)
            return value if isinstance(value, int) else 0

    def set_replay_highest(self, sender_id: str, highest: int) -> None:
        with self.lock:
            if self._state["replay"].get(sender_id) == highest:
                return
            self._state["replay"][sender_id] = highest
            self.save()

    # -- peers ------------------------------------------------------------
    def get_peer(self, public_id: str) -> dict[str, Any] | None:
        with self.lock:
            peer = self._state["peers"].get(public_id)
            return dict(peer) if isinstance(peer, dict) else None

    def upsert_peer(self, public_id: str, **fields: Any) -> dict[str, Any]:
        with self.lock:
            peer = self._state["peers"].setdefault(public_id, {"publicId": public_id})
            peer.update(fields)
            self.save()
            return dict(peer)

    def peers(self) -> list[dict[str, Any]]:
        with self.lock:
            return [dict(peer) for peer in self._state["peers"].values()]

    # -- conversations ----------------------------------------------------
    def conversation(self, conversation_id: str) -> dict[str, Any] | None:
        with self.lock:
            conversation = self._state["conversations"].get(conversation_id)
            return dict(conversation) if isinstance(conversation, dict) else None

    def upsert_conversation(self, conversation_id: str, **fields: Any) -> dict[str, Any]:
        with self.lock:
            conversation = self._state["conversations"].setdefault(
                conversation_id,
                {
                    "id": conversation_id,
                    "kind": "vlan",
                    "peerId": None,
                    "state": "active",
                    "requestId": None,
                    "requestExpiresAtMs": None,
                    "lastMessageAtMs": 0,
                    "unreadCount": 0,
                },
            )
            conversation.update(fields)
            self.save()
            return dict(conversation)

    def conversations(self) -> list[dict[str, Any]]:
        with self.lock:
            return [dict(conversation) for conversation in self._state["conversations"].values()]

    # -- tracker map cache ------------------------------------------------
    def map_state(self) -> dict[str, Any]:
        with self.lock:
            return dict(self._state["map"])

    def set_map_state(self, **fields: Any) -> None:
        with self.lock:
            self._state["map"].update(fields)
            self.save()

    def clear_map(self) -> None:
        with self.lock:
            self._state["map"] = {}
            self.save()

    def iter_messages(self) -> Iterable[dict[str, Any]]:
        with self.lock:
            snapshot = [
                dict(message)
                for messages in self._state["messages"].values()
                for message in messages
            ]
        return iter(snapshot)
