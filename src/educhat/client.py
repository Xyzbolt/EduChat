"""EduChat node and supernode client.

This module implements the v1 group-chat path: discovery, challenge
registration, VLAN and university messages, supernode relay, tracker map
updates, tracker reset, and TCP history catch-up.
"""

from __future__ import annotations

import json
import queue
import random
import threading
import time
import uuid
from collections.abc import Callable
from typing import Any

from .canonical import (
    CanonicalJSONError,
    dump_bytes,
    require_int,
    require_str,
    validate_group_fields,
)
from .constants import (
    DISCOVERY_WINDOW_MS,
    GROUP_MESSAGE_MAX,
    GROUP_TEXT_MAX,
    HISTORY_LIMIT,
    MAX_UDP_DATAGRAM,
    RELAY_ACK_TIMEOUT_MS,
    RELAY_RETRY_MS,
    SUPERNODE_CHECK_INTERVAL_MS,
    SUPERNODE_CHECK_TIMEOUT_MS,
    TCP_HISTORY_HEADER_MAX,
    TRACKER_BACKOFF_MAX_MS,
    TRACKER_BACKOFF_START_MS,
    TRACKER_RESET_JITTER_MS,
    TRACKER_RETRY_MS,
    TRACKER_TIMEOUT_MS,
    UDP_CHAT_PORT,
    UDP_TRACKER_PORT,
)
from .envelope import (
    build_device_packet,
    decode_datagram,
    packet_size,
    validate_device_packet,
    verify_device_packet,
    verify_tracker_packet,
)
from .identity import Identity, IdentityStore
from .network import (
    Address,
    NetworkInfo,
    TcpServer,
    UdpEndpoint,
    chat_address,
    discover_network,
    format_address,
    recv_frame_header,
    send_frame,
    split_address,
    tcp_request,
)
from .replay import ReplayTracker
from .storage import Store

StatusCallback = Callable[[str, str], None]
MessageCallback = Callable[[dict[str, Any]], None]
RegisteredCallback = Callable[[dict[str, Any]], None]
MapCallback = Callable[[dict[str, Any]], None]


class EduChatError(RuntimeError):
    """Raised when the client cannot satisfy a protocol operation."""


class RegistrationFull(EduChatError):
    def __init__(self, reason: str, retry_after_ms: int) -> None:
        super().__init__(f"tracker is full ({reason})")
        self.reason = reason
        self.retry_after_ms = retry_after_ms


class EduChatClient:
    def __init__(
        self,
        identity: Identity,
        identity_store: IdentityStore,
        store: Store,
        *,
        tracker_public_id: str,
        tracker_address: str | None = None,
        port: int = UDP_CHAT_PORT,
        tcp_port: int = 5002,
        network: NetworkInfo | None = None,
        on_status: StatusCallback | None = None,
        on_message: MessageCallback | None = None,
        on_registered: RegisteredCallback | None = None,
        on_map: MapCallback | None = None,
    ) -> None:
        self.identity = identity
        self.identity_store = identity_store
        self.store = store
        self.tracker_public_id = tracker_public_id
        self.port = port
        self.tcp_port = tcp_port
        self.on_status = on_status
        self.on_message = on_message
        self.on_registered = on_registered
        self.on_map = on_map

        self.network = network
        self.role: str | None = None
        self.subnet: str | None = None
        self.prefix: int | None = None
        self.local_supernode: dict[str, Any] | None = None
        self.map_epoch = 0
        self.tracker_boot_id = 0
        self.tracker_address: Address | None = (
            split_address(tracker_address) if tracker_address else None
        )
        self._tracker_last_ok = 0.0
        self._map_entries: dict[str, dict[str, Any]] = {}
        self._map_assemblies: dict[str, dict[str, Any]] = {}
        self._map_lock = threading.Lock()

        self._udp: UdpEndpoint | None = None
        self._tcp: TcpServer | None = None
        self._running = False
        self._connect_stop = threading.Event()
        self._connecting = False
        self._connect_lock = threading.Lock()
        self._discovery_candidates: set[str] = set()
        self._discovery_lock = threading.Lock()
        self._responses: dict[str, queue.Queue[dict[str, Any]]] = {}
        self._responses_lock = threading.Lock()
        self._ack_waiters: dict[str, list[dict[str, Any]]] = {}
        self._ack_lock = threading.Lock()
        self._relayed_resets: set[str] = set()
        self._last_supernode_check = 0.0

        self._replay = ReplayTracker(
            highest_provider=store.replay_highest,
            highest_recorder=store.set_replay_highest,
        )
        self._load_cached_state()

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------
    def start(self) -> None:
        if self._running:
            return
        if self.network is None:
            self.network = discover_network()
        try:
            self._udp = UdpEndpoint(self.port, broadcast=True)
        except OSError as exc:
            raise EduChatError(f"cannot bind UDP {self.port}: {exc}") from exc
        try:
            self._tcp = TcpServer(self._handle_tcp, port=self.tcp_port)
        except OSError as exc:
            self._udp.close()
            self._udp = None
            raise EduChatError(f"cannot bind TCP {self.tcp_port}: {exc}") from exc
        self._running = True
        self._udp.start(self._handle_datagram)
        self._tcp.start()
        self._set_status("starting", "EduChat is starting")
        thread = threading.Thread(target=self._connect_loop, name="educhat-connect", daemon=True)
        thread.start()

    def stop(self) -> None:
        self._running = False
        self._connect_stop.set()
        if self._udp is not None:
            self._udp.close()
            self._udp = None
        if self._tcp is not None:
            self._tcp.close()
            self._tcp = None
        self._set_status("offline", "EduChat stopped")

    def reconnect(self) -> None:
        if not self._running:
            return
        self._connect_stop.clear()
        with self._connect_lock:
            if self._connecting:
                return
        threading.Thread(target=self._connect_loop, name="educhat-reconnect", daemon=True).start()

    def refresh_network(self) -> None:
        if not self._running:
            return
        try:
            self.network = discover_network()
        except Exception as exc:
            self._set_status("offline", f"No local network: {exc}")
            return
        self.reconnect()

    def _connect_loop(self) -> None:
        with self._connect_lock:
            if self._connecting:
                return
            self._connecting = True
        backoff = TRACKER_BACKOFF_START_MS
        try:
            while self._running:
                try:
                    self._set_status("discovering", "Looking for the tracker")
                    self._register()
                    self._set_status("online", self._status_text())
                    self._sync_history()
                    return
                except RegistrationFull as exc:
                    self._set_status("offline", f"Network busy ({exc.reason}); retrying")
                    wait_ms = exc.retry_after_ms
                except Exception as exc:
                    self._set_status("offline", str(exc))
                    wait_ms = backoff
                    backoff = min(backoff * 2, TRACKER_BACKOFF_MAX_MS)
                if not self._running:
                    return
                if self._connect_stop.wait(wait_ms / 1000):
                    return
        finally:
            with self._connect_lock:
                self._connecting = False

    # ------------------------------------------------------------------
    # Status, profiles, and cached state
    # ------------------------------------------------------------------
    @property
    def public_id(self) -> str:
        return self.identity.public_id

    @property
    def display_name(self) -> str:
        return self.identity.display_name

    def is_supernode(self) -> bool:
        return self.role == "supernode"

    def _set_status(self, state: str, detail: str) -> None:
        if self.on_status is not None:
            self.on_status(state, detail)

    def _status_text(self) -> str:
        if self.is_supernode():
            return "Online as supernode"
        return "Online"

    def _load_cached_state(self) -> None:
        cached = self.store.map_state()
        boot = cached.get("trackerBootId")
        if isinstance(boot, int) and not isinstance(boot, bool):
            self.tracker_boot_id = boot
        epoch = cached.get("mapEpoch")
        if isinstance(epoch, int) and not isinstance(epoch, bool):
            self.map_epoch = epoch
        entries_json = cached.get("entriesJson")
        if isinstance(entries_json, str) and entries_json:
            try:
                entries = json.loads(entries_json)
                if isinstance(entries, dict):
                    self._map_entries = {
                        str(subnet): value
                        for subnet, value in entries.items()
                        if isinstance(value, dict)
                    }
            except json.JSONDecodeError:
                pass
        local = cached.get("localSupernode")
        if isinstance(local, dict):
            self.local_supernode = local
        if self.tracker_address is None:
            address = cached.get("trackerAddress")
            if isinstance(address, str) and address:
                try:
                    self.tracker_address = split_address(address)
                except Exception:
                    self.tracker_address = None

    def _store_map(self) -> None:
        self.store.set_map_state(
            trackerBootId=self.tracker_boot_id,
            mapEpoch=self.map_epoch,
            localSupernodeId=(self.local_supernode or {}).get("public_id"),
            localSupernodeAddress=(self.local_supernode or {}).get("address"),
            localSupernode=self.local_supernode,
            entriesJson=json.dumps(self._map_entries, sort_keys=True, separators=(",", ":")),
            trackerAddress=format_address(self.tracker_address) if self.tracker_address else None,
        )

    def _next_seq(self) -> int:
        seq = self.identity.next_seq()
        self.identity_store.save(self.identity)
        return seq

    # ------------------------------------------------------------------
    # Registration
    # ------------------------------------------------------------------
    def _discover_tracker(self) -> list[Address]:
        candidates: set[Address] = set()
        if self.tracker_address is not None:
            candidates.add(self.tracker_address)
        with self._discovery_lock:
            self._discovery_candidates.clear()
        if self.network is None or self._udp is None:
            return list(candidates)
        message = b"WHO_IS_TRACKER?"
        for target_port in (UDP_TRACKER_PORT, UDP_CHAT_PORT):
            try:
                self._udp.broadcast_bytes(message, self.network.broadcast, target_port)
            except OSError:
                pass
        time.sleep(DISCOVERY_WINDOW_MS / 1000)
        with self._discovery_lock:
            discovered = set(self._discovery_candidates)
        for host in discovered:
            candidates.add((host, UDP_TRACKER_PORT))
        return list(candidates)

    def _register(self) -> None:
        candidates = self._discover_tracker()
        if not candidates:
            raise EduChatError("tracker not found")
        errors: list[str] = []
        for candidate in candidates:
            try:
                self._register_with(candidate)
                return
            except RegistrationFull:
                raise
            except Exception as exc:
                errors.append(str(exc))
        raise EduChatError("tracker registration failed: " + "; ".join(errors[-2:]))

    def _new_response_queue(self, nonce: str) -> queue.Queue[dict[str, Any]]:
        response_queue: queue.Queue[dict[str, Any]] = queue.Queue()
        with self._responses_lock:
            self._responses[nonce] = response_queue
        return response_queue

    def _drop_response_queue(self, nonce: str) -> None:
        with self._responses_lock:
            self._responses.pop(nonce, None)

    @staticmethod
    def _wait_for_type(
        response_queue: queue.Queue[dict[str, Any]],
        message_types: tuple[str, ...],
        timeout: float,
    ) -> dict[str, Any] | None:
        deadline = time.monotonic() + timeout
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return None
            try:
                packet = response_queue.get(timeout=remaining)
            except queue.Empty:
                return None
            if packet.get("message_type") in message_types:
                return packet

    def _register_with(self, tracker: Address) -> None:
        if self.network is None or self._udp is None:
            raise EduChatError("network is not ready")
        attempts = max(1, TRACKER_TIMEOUT_MS // TRACKER_RETRY_MS)
        last_error = "no response"
        for _ in range(attempts):
            nonce = str(uuid.uuid4())
            response_queue = self._new_response_queue(nonce)
            try:
                request = build_device_packet(
                    signing_key=self.identity.signing_private,
                    public_id=self.public_id,
                    message_type="connection-request",
                    seq=self._next_seq(),
                    request_nonce=nonce,
                )
                self._udp.send(request, tracker)
                challenge = self._wait_for_type(
                    response_queue, ("connection-challenge",), TRACKER_RETRY_MS / 1000
                )
                if challenge is None:
                    last_error = "no challenge"
                    continue
                challenge_value = require_str(challenge.get("challenge"), "challenge")
                require_int(challenge.get("expires_in_ms"), "expires_in_ms", 1)
                confirm = build_device_packet(
                    signing_key=self.identity.signing_private,
                    public_id=self.public_id,
                    message_type="connection-confirm",
                    seq=self._next_seq(),
                    request_nonce=challenge["request_nonce"],
                    fields={
                        "challenge": challenge_value,
                        "encryption_key": self.identity.encryption_public_b64,
                        "subnet": self.network.subnet,
                        "prefix": self.network.prefix,
                        "listen_port": self._udp.port,
                    },
                )
                self._udp.send(confirm, tracker)
                response = self._wait_for_type(
                    response_queue, ("connection-response", "registry-full"), 2.0
                )
                if response is None:
                    # The response may have been lost; one identical retry is safe.
                    self._udp.send(confirm, tracker)
                    response = self._wait_for_type(
                        response_queue, ("connection-response", "registry-full"), 2.0
                    )
                if response is None:
                    last_error = "no registration response"
                    continue
                if response.get("message_type") == "registry-full":
                    reason = require_str(response.get("reason"), "reason")
                    retry_after = require_int(response.get("retry_after_ms"), "retry_after_ms", 1)
                    raise RegistrationFull(reason, retry_after)
                self._apply_registration(response, tracker)
                return
            finally:
                self._drop_response_queue(nonce)
        raise EduChatError(last_error)

    def _apply_registration(self, response: dict[str, Any], tracker: Address) -> None:
        role = require_str(response.get("role"), "role")
        if role not in ("user", "supernode"):
            raise EduChatError("tracker returned an invalid role")
        subnet = require_str(response.get("subnet"), "subnet")
        map_epoch = require_int(response.get("map_epoch"), "map_epoch", 0)
        boot_id = require_int(response.get("tracker_boot_id"), "tracker_boot_id", 0)
        local = response.get("local_supernode")
        if local is not None and not isinstance(local, dict):
            raise EduChatError("invalid local_supernode")

        if boot_id != self.tracker_boot_id:
            self._map_entries = {}
        self.role = role
        self.subnet = subnet
        self.prefix = self.network.prefix if self.network else None
        self.local_supernode = local
        self.map_epoch = map_epoch
        self.tracker_boot_id = boot_id
        self.tracker_address = tracker
        self._tracker_last_ok = time.monotonic()
        if role == "supernode" and self.network is not None:
            self._map_entries[subnet] = {
                "public_id": self.public_id,
                "address": format_address((self.network.local_ip, self.port)),
            }
        self._store_map()
        if self.on_registered is not None:
            self.on_registered(
                {
                    "role": role,
                    "subnet": subnet,
                    "prefix": self.prefix,
                    "local_supernode": local,
                    "map_epoch": map_epoch,
                    "tracker_boot_id": boot_id,
                }
            )

    # ------------------------------------------------------------------
    # UDP receive path
    # ------------------------------------------------------------------
    def _handle_datagram(self, data: bytes, source: Address) -> None:
        if data == b"WHO_IS_TRACKER?":
            self._reply_tracker_hint(source)
            return
        if data.startswith(b"TRACKER_IS "):
            self._collect_tracker_hint(data, source)
            return
        try:
            packet = decode_datagram(data)
        except Exception:
            return

        looks_like_tracker = "seq" not in packet and "timestamp_ms" not in packet
        if looks_like_tracker:
            if verify_tracker_packet(packet, self.tracker_public_id):
                self._handle_tracker_packet(packet, data, source)
            return

        if not verify_device_packet(packet):
            return
        message_type = packet.get("message_type")
        if message_type == "group-message":
            self._handle_group_message(packet, source)
        elif message_type == "broadcast-request":
            self._handle_broadcast_request(packet, source)
        elif message_type == "relay-ack":
            self._handle_relay_ack(packet, source)

    def _reply_tracker_hint(self, source: Address) -> None:
        if self.tracker_address is None or self._udp is None:
            return
        if time.monotonic() - self._tracker_last_ok > 600:
            return
        host = self.tracker_address[0]
        try:
            self._udp.send_bytes(f"TRACKER_IS {host}".encode("ascii"), source)
        except OSError:
            pass

    def _collect_tracker_hint(self, data: bytes, source: Address) -> None:
        try:
            text = data.decode("ascii")
        except UnicodeDecodeError:
            return
        parts = text.split()
        if len(parts) != 2 or parts[0] != "TRACKER_IS":
            return
        try:
            host = parts[1]
            # Only a syntactically valid IPv4 address is a candidate.
            import ipaddress

            ipaddress.IPv4Address(host)
        except ValueError:
            return
        with self._discovery_lock:
            self._discovery_candidates.add(host)

    def _handle_tracker_packet(self, packet: dict[str, Any], data: bytes, source: Address) -> None:
        message_type = packet.get("message_type")
        nonce = packet.get("request_nonce")
        if isinstance(nonce, str):
            with self._responses_lock:
                response_queue = self._responses.get(nonce)
            if response_queue is not None:
                response_queue.put(packet)

        if message_type == "supernode-update":
            self._handle_supernode_update(packet)
        elif message_type == "tracker-reset":
            self._handle_tracker_reset(packet, data, source)
        elif message_type == "supernode-probe":
            self._handle_supernode_probe(packet, source)
        elif message_type == "supernode-offer":
            self._handle_supernode_offer(packet, source)

    def _handle_supernode_probe(self, packet: dict[str, Any], source: Address) -> None:
        if not self.is_supernode() or self._udp is None:
            return
        supernode_id = packet.get("supernode_id")
        if supernode_id != self.public_id:
            return
        nonce = packet.get("request_nonce")
        if not isinstance(nonce, str):
            return
        response = build_device_packet(
            signing_key=self.identity.signing_private,
            public_id=self.public_id,
            message_type="supernode-probe-response",
            seq=self._next_seq(),
            request_nonce=nonce,
            fields={
                "supernode_id": self.public_id,
                "map_epoch": self.map_epoch,
            },
        )
        try:
            self._udp.send(response, source)
        except OSError:
            pass

    def _handle_supernode_offer(self, packet: dict[str, Any], source: Address) -> None:
        if self.role != "user" or self._udp is None:
            return
        subnet = packet.get("subnet")
        map_epoch = packet.get("map_epoch")
        boot_id = packet.get("tracker_boot_id")
        nonce = packet.get("request_nonce")
        if subnet != self.subnet or boot_id != self.tracker_boot_id:
            return
        if not isinstance(map_epoch, int) or not isinstance(nonce, str):
            return
        accept = build_device_packet(
            signing_key=self.identity.signing_private,
            public_id=self.public_id,
            message_type="supernode-accept",
            seq=self._next_seq(),
            request_nonce=nonce,
            fields={"subnet": subnet, "map_epoch": map_epoch},
        )
        try:
            self._udp.send(accept, source)
        except OSError:
            return
        self.role = "supernode"
        self.map_epoch = max(self.map_epoch, map_epoch)
        if self.network is not None:
            self.local_supernode = {
                "public_id": self.public_id,
                "address": format_address((self.network.local_ip, self.port)),
            }
            self._map_entries[subnet] = self.local_supernode
            self._store_map()
            self._set_status("online", "Promoted to supernode")

    def _handle_tracker_reset(self, packet: dict[str, Any], data: bytes, source: Address) -> None:
        boot_id = packet.get("tracker_boot_id")
        reset_id = packet.get("reset_id")
        if not isinstance(boot_id, int) or not isinstance(reset_id, str):
            return
        if self.is_supernode():
            self._relay_tracker_reset(data, reset_id, source)
        if boot_id == self.tracker_boot_id:
            return
        self.tracker_boot_id = boot_id
        self.map_epoch = 0
        self.local_supernode = None
        with self._map_lock:
            self._map_entries.clear()
            self._map_assemblies.clear()
        self.store.clear_map()
        self._set_status("offline", "Tracker restarted; re-registering")
        threading.Thread(
            target=self._reconnect_after_reset,
            name="educhat-reset-reconnect",
            daemon=True,
        ).start()

    def _reconnect_after_reset(self) -> None:
        if self._connect_stop.wait(random.uniform(0, TRACKER_RESET_JITTER_MS / 1000)):
            return
        self.reconnect()

    def _relay_tracker_reset(self, data: bytes, reset_id: str, source: Address) -> None:
        if reset_id in self._relayed_resets:
            return
        self._relayed_resets.add(reset_id)
        if len(self._relayed_resets) > 256:
            self._relayed_resets.clear()
        direct = self.tracker_address is not None and source[0] == self.tracker_address[0]
        self._broadcast_bytes(data)
        if direct:
            with self._map_lock:
                peers = [
                    entry
                    for entry in self._map_entries.values()
                    if isinstance(entry, dict)
                    and entry.get("public_id") != self.public_id
                    and isinstance(entry.get("address"), str)
                ]
            for entry in peers:
                try:
                    host, peer_port = split_address(entry["address"])
                    if self._udp is not None:
                        self._udp.send_bytes(data, (host, peer_port))
                except Exception:
                    continue

    # ------------------------------------------------------------------
    # Device receive path
    # ------------------------------------------------------------------
    def _handle_group_message(self, packet: dict[str, Any], source: Address) -> None:
        if self.network is None or not self.network.contains(source[0]):
            return
        channel = self._validate_inbound_group(packet)
        sender_id = packet["public_id"]
        if not self._replay.accept(sender_id, packet["seq"]):
            return
        if self.store.has_seen(packet["message_id"]):
            return
        message = self._message_from_packet(packet, outgoing=False)
        if not self.store.add_message(message):
            return
        self._emit_message(message)
        if self.is_supernode() and channel == "university":
            self._send_relay_ack(source, packet["message_id"], "stored")
            self._relay_to_peers(packet)

    def _handle_broadcast_request(self, packet: dict[str, Any], source: Address) -> None:
        if not self.is_supernode():
            return
        origin_subnet = packet.get("origin_subnet")
        payload = packet.get("payload")
        if not isinstance(origin_subnet, str) or not isinstance(payload, dict):
            return
        with self._map_lock:
            entry = self._map_entries.get(origin_subnet)
        if not isinstance(entry, dict) or entry.get("public_id") != packet.get("public_id"):
            return
        if not verify_device_packet(payload):
            return
        if payload.get("channel") != "university":
            return
        try:
            self._validate_inbound_group(payload)
        except CanonicalJSONError:
            return
        if payload.get("message_id") == packet.get("message_id"):
            return
        if self.store.has_seen(payload["message_id"]):
            self._send_relay_ack(source, payload["message_id"], "relayed")
            return
        message = self._message_from_packet(payload, outgoing=False)
        if self.store.add_message(message):
            self._broadcast_bytes(dump_bytes(payload))
            self._emit_message(message)
        self._send_relay_ack(source, payload["message_id"], "relayed")

    def _handle_relay_ack(self, packet: dict[str, Any], source: Address) -> None:
        if packet.get("channel") != "university":
            return
        ack_id = packet.get("ack_message_id")
        sender_id = packet.get("public_id")
        if not isinstance(ack_id, str) or not isinstance(sender_id, str):
            return
        if not self._is_known_supernode(sender_id):
            return
        with self._ack_lock:
            waiters = self._ack_waiters.get(ack_id, [])
            for waiter in waiters:
                if sender_id in waiter["expected"]:
                    waiter["event"].set()
                    waiter["packet"] = packet

    def _validate_inbound_group(self, packet: dict[str, Any]) -> str:
        channel = require_str(packet.get("channel"), "channel")
        if channel not in ("vlan", "university"):
            raise CanonicalJSONError("invalid channel")
        display_name = require_str(packet.get("display_name"), "display_name")
        message = require_str(packet.get("message"), "message")
        validate_group_fields(display_name, message, packet_size(packet))
        if packet_size(packet) > GROUP_MESSAGE_MAX:
            raise CanonicalJSONError("group message exceeds 800 bytes")
        return channel

    def _message_from_packet(self, packet: dict[str, Any], *, outgoing: bool) -> dict[str, Any]:
        return {
            "id": packet["message_id"],
            "conversationId": packet["channel"],
            "senderId": packet["public_id"],
            "senderName": packet.get("display_name", ""),
            "senderSeq": packet["seq"],
            "content": packet.get("message", ""),
            "timestampMs": packet["timestamp_ms"],
            "channel": packet["channel"],
            "type": "text",
            "state": "sent" if outgoing else "delivered",
            "isOutgoing": outgoing,
            "packet": packet,
        }

    def _emit_message(self, message: dict[str, Any]) -> None:
        if self.on_message is not None:
            self.on_message(message)

    # ------------------------------------------------------------------
    # Sending group messages
    # ------------------------------------------------------------------
    def send_group_message(self, text: str, channel: str = "vlan") -> dict[str, Any]:
        if not self._running or self._udp is None or self.network is None:
            raise EduChatError("EduChat is not running")
        if channel not in ("vlan", "university"):
            raise EduChatError("channel must be 'vlan' or 'university'")
        if len(text.encode("utf-8")) > GROUP_TEXT_MAX:
            raise EduChatError(f"message exceeds {GROUP_TEXT_MAX} UTF-8 bytes")
        if channel == "university" and self.local_supernode is None:
            raise EduChatError("university chat needs a local supernode")

        packet = build_device_packet(
            signing_key=self.identity.signing_private,
            public_id=self.public_id,
            message_type="group-message",
            seq=self._next_seq(),
            fields={
                "channel": channel,
                "display_name": self.identity.display_name,
                "message": text,
            },
        )
        validate_group_fields(self.identity.display_name, text, packet_size(packet))
        if packet_size(packet) > GROUP_MESSAGE_MAX:
            raise EduChatError(f"serialized message exceeds {GROUP_MESSAGE_MAX} bytes")

        message = self._message_from_packet(packet, outgoing=True)
        self.store.add_message(message)
        self._emit_message(message)
        self._broadcast_bytes(dump_bytes(packet))

        if channel == "university":
            if self.is_supernode():
                self._relay_to_peers(packet)
            else:
                threading.Thread(
                    target=self._watch_local_relay_ack,
                    args=(packet["message_id"],),
                    name="educhat-relay-ack",
                    daemon=True,
                ).start()
        return message

    def send_message(self, text: str) -> dict[str, Any]:
        return self.send_group_message(text, "vlan")

    def _watch_local_relay_ack(self, message_id: str) -> None:
        local = self.local_supernode
        if not isinstance(local, dict) or not isinstance(local.get("public_id"), str):
            return
        acked = self._wait_for_ack(
            message_id, {local["public_id"]}, RELAY_ACK_TIMEOUT_MS / 1000
        )
        if not acked:
            self.supernode_check("relay-timeout")

    def _relay_to_peers(self, packet: dict[str, Any]) -> None:
        if not self.is_supernode() or self._udp is None or self.subnet is None:
            return
        with self._map_lock:
            peers = [
                (entry.get("public_id"), entry.get("address"))
                for entry in self._map_entries.values()
                if isinstance(entry, dict)
                and entry.get("public_id") != self.public_id
                and isinstance(entry.get("address"), str)
            ]
        for peer_id, address in peers:
            if not isinstance(peer_id, str):
                continue
            try:
                host, port = split_address(address)
            except Exception:
                continue
            outer = build_device_packet(
                signing_key=self.identity.signing_private,
                public_id=self.public_id,
                message_type="broadcast-request",
                seq=self._next_seq(),
                fields={
                    "payload": packet,
                    "origin_subnet": self.subnet,
                    "map_epoch": self.map_epoch,
                },
            )
            threading.Thread(
                target=self._send_broadcast_request,
                args=(peer_id, (host, port), outer, packet["message_id"]),
                name="educhat-peer-relay",
                daemon=True,
            ).start()

    def _send_broadcast_request(
        self,
        peer_id: str,
        address: Address,
        packet: dict[str, Any],
        message_id: str,
    ) -> None:
        if self._udp is None:
            return
        waiter = self._register_ack_waiter(message_id, {peer_id})
        try:
            self._udp.send(packet, address)
            if waiter["event"].wait(RELAY_RETRY_MS / 1000):
                return
            self._udp.send(packet, address)
            waiter["event"].wait(RELAY_RETRY_MS / 1000)
        except OSError:
            pass
        finally:
            self._remove_ack_waiter(waiter)

    def _register_ack_waiter(self, message_id: str, expected: set[str]) -> dict[str, Any]:
        waiter = {"expected": expected, "event": threading.Event(), "packet": None}
        with self._ack_lock:
            self._ack_waiters.setdefault(message_id, []).append(waiter)
        return waiter

    def _remove_ack_waiter(self, waiter: dict[str, Any]) -> None:
        with self._ack_lock:
            for message_id, waiters in list(self._ack_waiters.items()):
                if waiter in waiters:
                    waiters.remove(waiter)
                    if not waiters:
                        del self._ack_waiters[message_id]
                    break

    def _wait_for_ack(self, message_id: str, expected: set[str], timeout: float) -> bool:
        waiter = self._register_ack_waiter(message_id, expected)
        try:
            return waiter["event"].wait(timeout)
        finally:
            self._remove_ack_waiter(waiter)

    def _send_relay_ack(self, address: Address, ack_message_id: str, reason: str) -> None:
        if self._udp is None:
            return
        packet = build_device_packet(
            signing_key=self.identity.signing_private,
            public_id=self.public_id,
            message_type="relay-ack",
            seq=self._next_seq(),
            fields={
                "ack_message_id": ack_message_id,
                "channel": "university",
                "reason": reason,
            },
        )
        try:
            self._udp.send(packet, address)
        except OSError:
            pass

    def _is_known_supernode(self, public_id: str) -> bool:
        if self.local_supernode is not None and self.local_supernode.get("public_id") == public_id:
            return True
        with self._map_lock:
            return any(
                isinstance(entry, dict) and entry.get("public_id") == public_id
                for entry in self._map_entries.values()
            )

    def supernode_check(self, reason: str) -> dict[str, Any] | None:
        if not self._running or self._udp is None or self.tracker_address is None:
            return None
        if self.local_supernode is None:
            return None
        now = time.monotonic()
        if (now - self._last_supernode_check) * 1000 < SUPERNODE_CHECK_INTERVAL_MS:
            return None
        self._last_supernode_check = now
        supernode_id = self.local_supernode.get("public_id")
        if not isinstance(supernode_id, str):
            return None
        nonce = str(uuid.uuid4())
        response_queue = self._new_response_queue(nonce)
        try:
            packet = build_device_packet(
                signing_key=self.identity.signing_private,
                public_id=self.public_id,
                message_type="supernode-check",
                seq=self._next_seq(),
                request_nonce=nonce,
                fields={
                    "supernode_id": supernode_id,
                    "reason": reason,
                },
            )
            self._udp.send(packet, self.tracker_address)
            response = self._wait_for_type(
                response_queue,
                ("supernode-check-response",),
                SUPERNODE_CHECK_TIMEOUT_MS / 1000,
            )
            if response is not None and response.get("alive") is False:
                self.local_supernode = None
                self._store_map()
                self._set_status("offline", "Supernode is offline; waiting for an update")
            return response
        except OSError:
            return None
        finally:
            self._drop_response_queue(nonce)

    # ------------------------------------------------------------------
    # Map updates
    # ------------------------------------------------------------------
    def _handle_supernode_update(self, packet: dict[str, Any]) -> None:
        update_id = packet.get("update_id")
        subnet = packet.get("subnet")
        entries = packet.get("entries")
        if not isinstance(update_id, str) or not isinstance(subnet, str) or not isinstance(entries, dict):
            return
        try:
            chunk_index = require_int(packet.get("chunk_index"), "chunk_index", 0)
            chunk_count = require_int(packet.get("chunk_count"), "chunk_count", 1, 64)
            map_epoch = require_int(packet.get("map_epoch"), "map_epoch", 0)
            boot_id = require_int(packet.get("tracker_boot_id"), "tracker_boot_id", 0)
        except CanonicalJSONError:
            return
        normalized_entries = {
            str(key): value
            for key, value in entries.items()
            if isinstance(value, dict)
            and isinstance(value.get("public_id"), str)
            and isinstance(value.get("address"), str)
        }
        with self._map_lock:
            assembly = self._map_assemblies.setdefault(
                update_id, {"chunk_count": chunk_count, "chunks": {}}
            )
            if assembly["chunk_count"] != chunk_count or chunk_index >= chunk_count:
                self._map_assemblies.pop(update_id, None)
                return
            assembly["chunks"][chunk_index] = normalized_entries
            if len(assembly["chunks"]) != chunk_count:
                return
            merged: dict[str, dict[str, Any]] = {}
            for index in range(chunk_count):
                merged.update(assembly["chunks"][index])
            self._map_assemblies.pop(update_id, None)

            if boot_id != self.tracker_boot_id:
                self.tracker_boot_id = boot_id
                self._map_entries = {}
                self.map_epoch = 0
            if map_epoch < self.map_epoch:
                return
            if subnet == "*":
                if not self.is_supernode():
                    return
                self._map_entries = merged
            elif self.is_supernode():
                if merged:
                    self._map_entries.update(merged)
                else:
                    self._map_entries.pop(subnet, None)
            elif subnet == self.subnet:
                if merged:
                    self._map_entries.update(merged)
                else:
                    self._map_entries.pop(subnet, None)
            else:
                return
            self.map_epoch = map_epoch
            local = self._map_entries.get(self.subnet) if self.subnet else None
            self.local_supernode = local if isinstance(local, dict) else None
            self._store_map()
        if self.on_map is not None:
            self.on_map(
                {
                    "map_epoch": self.map_epoch,
                    "local_supernode": self.local_supernode,
                    "entries": dict(self._map_entries),
                }
            )

    # ------------------------------------------------------------------
    # History over TCP
    # ------------------------------------------------------------------
    def _sync_history(self) -> None:
        if self.is_supernode() or self.local_supernode is None:
            return
        address = self.local_supernode.get("address")
        if not isinstance(address, str):
            return
        try:
            tcp_address = chat_address(address)
        except Exception:
            return
        attempts = 0
        while attempts < 2:
            attempts += 1
            try:
                nonce = str(uuid.uuid4())
                request = build_device_packet(
                    signing_key=self.identity.signing_private,
                    public_id=self.public_id,
                    message_type="history-request",
                    seq=self._next_seq(),
                    request_nonce=nonce,
                    fields={
                        "subnet": self.subnet,
                        "channels": ["vlan", "university"],
                        "after_timestamp_ms": 0,
                        "limit": HISTORY_LIMIT,
                    },
                )
                response = tcp_request(
                    tcp_address,
                    request,
                    max_header=TCP_HISTORY_HEADER_MAX,
                )
                validate_device_packet(response, self.local_supernode["public_id"])
                self._merge_history(response)
                return
            except Exception:
                continue
        self.supernode_check("history-timeout")

    def _merge_history(self, response: dict[str, Any]) -> None:
        messages = response.get("messages")
        if not isinstance(messages, list):
            return
        for packet in messages:
            if not isinstance(packet, dict) or not verify_device_packet(packet):
                continue
            try:
                channel = self._validate_inbound_group(packet)
            except CanonicalJSONError:
                continue
            if channel not in ("vlan", "university"):
                continue
            if self.store.has_seen(packet["message_id"]):
                continue
            message = self._message_from_packet(packet, outgoing=False)
            if self.store.add_message(message):
                self._emit_message(message)

    def _handle_tcp(self, connection: Any, source: Address) -> None:
        if not self.is_supernode() or self.network is None:
            return
        if not self.network.contains(source[0]):
            return
        header = recv_frame_header(connection)
        if header.get("message_type") != "history-request":
            return
        validate_device_packet(header)
        if header.get("subnet") != self.subnet:
            return
        channels = header.get("channels")
        if not isinstance(channels, list) or any(channel not in ("vlan", "university") for channel in channels):
            return
        try:
            after = require_int(header.get("after_timestamp_ms"), "after_timestamp_ms", 0)
            limit = require_int(header.get("limit"), "limit", 1, HISTORY_LIMIT)
        except CanonicalJSONError:
            return
        collected: list[dict[str, Any]] = []
        for channel in channels:
            collected.extend(
                self.store.recent_channel_messages(channel, after, limit)
            )
        packets = [
            message["packet"]
            for message in collected
            if isinstance(message.get("packet"), dict)
        ]
        response = build_device_packet(
            signing_key=self.identity.signing_private,
            public_id=self.public_id,
            message_type="history-response",
            seq=self._next_seq(),
            fields={"messages": packets},
        )
        send_frame(connection, response, max_header=TCP_HISTORY_HEADER_MAX)

    # ------------------------------------------------------------------
    # Small helpers
    # ------------------------------------------------------------------
    def _broadcast_bytes(self, data: bytes) -> None:
        if self._udp is None or self.network is None:
            return
        if len(data) > MAX_UDP_DATAGRAM:
            raise EduChatError("datagram exceeds 1200 bytes")
        try:
            self._udp.broadcast_bytes(data, self.network.broadcast, UDP_CHAT_PORT)
        except OSError:
            pass

    def messages(self, conversation_id: str, limit: int | None = None) -> list[dict[str, Any]]:
        return self.store.messages(conversation_id, limit)

    def conversations(self) -> list[dict[str, Any]]:
        return self.store.conversations()

    def registration_info(self) -> dict[str, Any]:
        return {
            "public_id": self.public_id,
            "display_name": self.display_name,
            "role": self.role,
            "subnet": self.subnet,
            "prefix": self.prefix,
            "local_supernode": self.local_supernode,
            "map_epoch": self.map_epoch,
            "tracker_boot_id": self.tracker_boot_id,
            "tracker_address": format_address(self.tracker_address) if self.tracker_address else None,
        }
