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
from pathlib import Path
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
    CHANNELS,
    DISCOVERY_WINDOW_MS,
    DM_ACK_TIMEOUT_MS,
    DM_PACKET_MAX,
    DM_REQUEST_RETRY_MS,
    DM_REQUEST_TIMEOUT_MS,
    DM_REQUEST_TTL_MS,
    DM_TEXT_MAX,
    FILE_MAX_BYTES,
    FILE_OFFER_SKEW_MS,
    FILE_OFFER_TTL_MS,
    GROUP_MESSAGE_MAX,
    GROUP_TEXT_MAX,
    HISTORY_LIMIT,
    INVENTORY_CHUNK_GAP_MS,
    INVENTORY_IDS_PER_CHUNK,
    INVENTORY_INTERVAL_MS,
    MAX_UDP_DATAGRAM,
    NACK_MAX_IDS,
    PRESENCE_TIMEOUT_MS,
    RELAY_ACK_TIMEOUT_MS,
    RELAY_RETRY_MS,
    SUPERNODE_CHECK_INTERVAL_MS,
    SUPERNODE_CHECK_TIMEOUT_MS,
    TCP_HEADER_MAX,
    TCP_HISTORY_HEADER_MAX,
    TCP_IDLE_TIMEOUT_MS,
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
from . import crypto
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
from .storage import Store, dm_conversation_id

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
        self._inventory_assemblies: dict[str, dict[str, Any]] = {}
        self._inventory_lock = threading.Lock()
        self._inventory_stop = threading.Event()
        self._inventory_thread: threading.Thread | None = None

        self._replay = ReplayTracker(
            highest_provider=store.replay_highest,
            highest_recorder=store.set_replay_highest,
        )
        self._dm_pending: dict[str, dict[str, Any]] = {}
        self._dm_lock = threading.Lock()
        self._file_offers: dict[str, dict[str, Any]] = {}
        self._file_lock = threading.Lock()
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
        self._stop_inventory()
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
        if role == "supernode":
            self._start_inventory()
        else:
            self._stop_inventory()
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
        elif message_type == "presence-request":
            self._handle_presence_request(packet, source)
        elif message_type == "presence-response":
            self._handle_presence_response(packet, source)
        elif message_type == "dm-request":
            self._handle_dm_request(packet, source)
        elif message_type == "dm-response":
            self._handle_dm_response(packet, source)
        elif message_type == "dm-message":
            self._handle_dm_message(packet, source)
        elif message_type == "dm-ack":
            self._handle_dm_ack(packet, source)
        elif message_type == "file-offer":
            self._handle_file_offer(packet, source)
        elif message_type == "file-accept":
            self._handle_file_accept(packet, source)
        elif message_type == "file-decline":
            self._handle_file_decline(packet, source)
        elif message_type == "inventory":
            self._handle_inventory(packet, source)
        elif message_type == "nack":
            self._handle_nack(packet, source)
        elif message_type == "recovery-response":
            self._handle_recovery_response(packet, source)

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
    # Inventory and NACK recovery
    # ------------------------------------------------------------------
    def _start_inventory(self) -> None:
        if not self.is_supernode() or self._running is False:
            return
        if self._inventory_thread is not None and self._inventory_thread.is_alive():
            return
        self._inventory_stop.clear()
        thread = threading.Thread(
            target=self._inventory_loop,
            name="educhat-inventory",
            daemon=True,
        )
        self._inventory_thread = thread
        thread.start()

    def _stop_inventory(self) -> None:
        self._inventory_stop.set()
        thread = self._inventory_thread
        if thread is not None and thread.is_alive() and thread is not threading.current_thread():
            thread.join(timeout=1)
        self._inventory_thread = None

    def _inventory_loop(self) -> None:
        interval = INVENTORY_INTERVAL_MS / 1000
        while not self._inventory_stop.wait(interval):
            if not self.is_supernode():
                return
            try:
                self._send_inventory()
            except Exception:
                continue

    def _send_inventory(self) -> None:
        if not self.is_supernode():
            return
        for channel in CHANNELS:
            messages = self.store.recent_channel_messages(channel, 0, HISTORY_LIMIT)
            ids = [
                str(message.get("id"))
                for message in reversed(messages)
                if isinstance(message.get("id"), str)
            ]
            chunks = [
                ids[index : index + INVENTORY_IDS_PER_CHUNK]
                for index in range(0, len(ids), INVENTORY_IDS_PER_CHUNK)
            ] or [[]]
            inventory_id = str(uuid.uuid4())
            for index, chunk in enumerate(chunks):
                packet = build_device_packet(
                    signing_key=self.identity.signing_private,
                    public_id=self.public_id,
                    message_type="inventory",
                    seq=self._next_seq(),
                    fields={
                        "inventory_id": inventory_id,
                        "channel": channel,
                        "chunk_index": index,
                        "chunk_count": len(chunks),
                        "message_ids": chunk,
                    },
                )
                self._broadcast_bytes(dump_bytes(packet))
                if index + 1 < len(chunks):
                    time.sleep(INVENTORY_CHUNK_GAP_MS / 1000)

    def _handle_inventory(self, packet: dict[str, Any], source: Address) -> None:
        local = self.local_supernode
        if not isinstance(local, dict) or local.get("public_id") != packet.get("public_id"):
            return
        if self.network is not None and not self.network.contains(source[0]):
            return
        inventory_id = packet.get("inventory_id")
        channel = packet.get("channel")
        message_ids = packet.get("message_ids")
        if not isinstance(inventory_id, str) or channel not in CHANNELS:
            return
        if not isinstance(message_ids, list) or len(message_ids) > INVENTORY_IDS_PER_CHUNK:
            return
        if any(not isinstance(item, str) for item in message_ids):
            return
        try:
            index = require_int(packet.get("chunk_index"), "chunk_index", 0)
            count = require_int(packet.get("chunk_count"), "chunk_count", 1, 64)
        except CanonicalJSONError:
            return
        if index >= count:
            return

        now = int(time.time() * 1000)
        with self._inventory_lock:
            for key, stale in list(self._inventory_assemblies.items()):
                if stale["expires_at_ms"] <= now:
                    self._inventory_assemblies.pop(key, None)
            assembly = self._inventory_assemblies.setdefault(
                inventory_id,
                {
                    "channel": channel,
                    "chunk_count": count,
                    "chunks": {},
                    "expires_at_ms": now + 5000,
                },
            )
            if assembly["channel"] != channel or assembly["chunk_count"] != count:
                return
            if index in assembly["chunks"]:
                return
            assembly["chunks"][index] = list(message_ids)
            if len(assembly["chunks"]) != count:
                return
            chunks = [assembly["chunks"][number] for number in range(count)]
            self._inventory_assemblies.pop(inventory_id, None)

        advertised: list[str] = []
        for chunk in chunks:
            advertised.extend(chunk)
        missing = [message_id for message_id in advertised if not self.store.has_seen(message_id)]
        if not missing:
            return
        if len(missing) > NACK_MAX_IDS:
            self._sync_history()
            return

        address = local.get("address")
        if not isinstance(address, str):
            return
        try:
            target = split_address(address)
        except ValueError:
            return
        packet = build_device_packet(
            signing_key=self.identity.signing_private,
            public_id=self.public_id,
            message_type="nack",
            seq=self._next_seq(),
            fields={"target_id": local.get("public_id"), "missing_ids": missing},
        )
        if packet_size(packet) <= MAX_UDP_DATAGRAM:
            self._udp.send(packet, target)

    def _handle_nack(self, packet: dict[str, Any], source: Address) -> None:
        if not self.is_supernode() or packet.get("target_id") != self.public_id:
            return
        if self.network is not None and not self.network.contains(source[0]):
            return
        missing_ids = packet.get("missing_ids")
        if not isinstance(missing_ids, list) or not 1 <= len(missing_ids) <= NACK_MAX_IDS:
            return
        if any(not isinstance(item, str) for item in missing_ids):
            return
        if self._udp is None:
            return
        for message_id in missing_ids:
            message = self.store.message_by_id(message_id)
            payload = message.get("packet") if isinstance(message, dict) else None
            if not isinstance(payload, dict) or not verify_device_packet(payload):
                continue
            response = build_device_packet(
                signing_key=self.identity.signing_private,
                public_id=self.public_id,
                message_type="recovery-response",
                seq=self._next_seq(),
                fields={"payload": payload},
            )
            try:
                self._udp.send(response, source, limit=MAX_UDP_DATAGRAM)
            except OSError:
                continue

    def _handle_recovery_response(self, packet: dict[str, Any], source: Address) -> None:
        local = self.local_supernode
        if not isinstance(local, dict) or local.get("public_id") != packet.get("public_id"):
            return
        if self.network is not None and not self.network.contains(source[0]):
            return
        payload = packet.get("payload")
        if isinstance(payload, dict):
            self._accept_historical_packet(payload)

    def _accept_historical_packet(self, packet: dict[str, Any]) -> bool:
        if not verify_device_packet(packet):
            return False
        try:
            channel = self._validate_inbound_group(packet)
        except CanonicalJSONError:
            return False
        if channel not in CHANNELS or self.store.has_seen(packet["message_id"]):
            return False
        message = self._message_from_packet(packet, outgoing=False)
        if not self.store.add_message(message):
            return False
        self._emit_message(message)
        return True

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
                if response.get("message_type") != "history-response":
                    continue
                if response.get("request_nonce") != nonce:
                    continue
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
            if isinstance(packet, dict):
                self._accept_historical_packet(packet)

    def _handle_tcp(self, connection: Any, source: Address) -> None:
        if self.network is None or not self.network.contains(source[0]):
            return
        try:
            header = recv_frame_header(connection, max_header=max(TCP_HEADER_MAX, TCP_HISTORY_HEADER_MAX))
        except Exception:
            return
        if not verify_device_packet(header):
            return
        message_type = header.get("message_type")
        if message_type == "history-request":
            self._handle_history_request(connection, header)
        elif message_type == "file-transfer":
            self._handle_file_transfer(connection, header)

    def _handle_history_request(self, connection: Any, header: dict[str, Any]) -> None:
        if not self.is_supernode():
            return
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
            collected.extend(self.store.recent_channel_messages(channel, after, limit))
        packets = [message["packet"] for message in collected if isinstance(message.get("packet"), dict)]
        response = build_device_packet(
            signing_key=self.identity.signing_private,
            public_id=self.public_id,
            message_type="history-response",
            seq=self._next_seq(),
            request_nonce=header.get("request_nonce"),
            fields={"messages": packets},
        )
        send_frame(connection, response, max_header=TCP_HISTORY_HEADER_MAX)

    def _handle_file_transfer(self, connection: Any, header: dict[str, Any]) -> None:
        import hashlib
        target_id = header.get("target_id")
        if target_id != self.public_id:
            return
        file_id = header.get("file_id")
        if not isinstance(file_id, str):
            return
        with self._file_lock:
            offer = self._file_offers.get(file_id)
        if not offer or offer.get("direction") != "in" or offer.get("state") != "accepted":
            return
        if header.get("public_id") != offer.get("peer_id"):
            return
        if header.get("sha256") != offer.get("sha256") or header.get("size") != offer.get("size"):
            return
        payload_size = require_int(header.get("payload_size"), "payload_size", 0, FILE_MAX_BYTES)
        if payload_size != offer.get("size"):
            return
        # read payload
        remaining = payload_size
        chunks: list[bytes] = []
        connection.settimeout(TCP_IDLE_TIMEOUT_MS / 1000)
        while remaining > 0:
            chunk = connection.recv(min(65536, remaining))
            if not chunk:
                return
            chunks.append(chunk)
            remaining -= len(chunk)
        data = b"".join(chunks)
        digest = hashlib.sha256(data).hexdigest()
        if digest != offer.get("sha256"):
            return
        # save to downloads dir
        from .paths import data_dir
        downloads = data_dir() / "downloads"
        downloads.mkdir(parents=True, exist_ok=True)
        safe_name = Path(str(offer.get("name", "file"))).name or "file"
        dest = downloads / f"{file_id}_{safe_name}"
        dest.write_bytes(data)
        with self._file_lock:
            offer["state"] = "received"
            offer["saved_path"] = str(dest)
        msg = {
            "id": f"file:{file_id}",
            "conversationId": dm_conversation_id(str(offer.get("peer_id"))),
            "senderId": str(offer.get("peer_id")),
            "senderName": str(self.store.get_peer(str(offer.get("peer_id"))).get("displayName") if self.store.get_peer(str(offer.get("peer_id"))) else offer.get("peer_id"))[:32],
            "content": f"[file] {safe_name} ({len(data)} bytes) -> {dest}",
            "timestampMs": int(time.time() * 1000),
            "senderSeq": 0,
            "direction": "in",
            "state": "received",
            "isOutgoing": False,
        }
        self.store.add_message(msg)
        self._emit_message(msg)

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

    # ------------------------------------------------------------------
    # DM support (online-only)
    # ------------------------------------------------------------------
    def _dm_aad(self, message_id: str, sender_id: str, target_id: str, timestamp_ms: int) -> bytes:
        return crypto.dm_aad(message_id, sender_id, target_id, timestamp_ms)

    def _encrypt_for_peer(self, peer: dict[str, Any], *, message_id: str, target_id: str, timestamp_ms: int, text: str) -> tuple[str, str]:
        key_b64 = peer.get("encryptionKey")
        if not isinstance(key_b64, str):
            raise EduChatError("peer encryption key is unknown")
        peer_key = crypto.b64decode(key_b64)
        shared = crypto.derive_dm_key(self.identity.encryption_private, peer_key, self.public_id, target_id)
        nonce = crypto.random_nonce()
        aad = self._dm_aad(message_id, self.public_id, target_id, timestamp_ms)
        ciphertext = crypto.XChaCha20Poly1305.encrypt(shared, nonce, text.encode("utf-8"), aad)
        return crypto.b64encode(nonce), crypto.b64encode(ciphertext)

    def _decrypt_from_peer(self, packet: dict[str, Any]) -> str:
        sender_id = require_str(packet.get("public_id"), "public_id")
        target_id = require_str(packet.get("target_id"), "target_id")
        message_id = require_str(packet.get("message_id"), "message_id")
        timestamp_ms = require_int(packet.get("timestamp_ms"), "timestamp_ms", 1)
        nonce = crypto.b64decode(require_str(packet.get("nonce"), "nonce"))
        ciphertext = crypto.b64decode(require_str(packet.get("ciphertext"), "ciphertext"))
        sender_key_b64 = require_str(packet.get("encryption_key"), "encryption_key")
        sender_key = crypto.b64decode(sender_key_b64)
        shared = crypto.derive_dm_key(self.identity.encryption_private, sender_key, self.public_id, sender_id)
        aad = self._dm_aad(message_id, sender_id, target_id, timestamp_ms)
        plaintext = crypto.XChaCha20Poly1305.decrypt(shared, nonce, ciphertext, aad)
        text = plaintext.decode("utf-8")
        if len(text.encode("utf-8")) > DM_TEXT_MAX:
            raise EduChatError("DM text is too large")
        return text

    def _remember_peer(self, public_id: str, **fields: Any) -> dict[str, Any]:
        return self.store.upsert_peer(public_id, **fields)

    def lookup_peer(self, public_id: str, timeout: float = 2.0) -> dict[str, Any] | None:
        if self._udp is None or self.tracker_address is None:
            cached = self.store.get_peer(public_id)
            return cached
        nonce = str(uuid.uuid4())
        q = self._new_response_queue(nonce)
        try:
            packet = build_device_packet(
                signing_key=self.identity.signing_private,
                public_id=self.public_id,
                message_type="lookup-request",
                seq=self._next_seq(),
                request_nonce=nonce,
                fields={"target_id": public_id},
            )
            self._udp.send(packet, self.tracker_address)
            response = self._wait_for_type(q, ("lookup-response",), timeout)
        finally:
            self._drop_response_queue(nonce)
        if response is None:
            return self.store.get_peer(public_id)
        found = response.get("found") is True
        if not found:
            return self.store.get_peer(public_id)
        address = response.get("address")
        enc = response.get("encryption_key")
        if not isinstance(address, str) or not isinstance(enc, str):
            return self.store.get_peer(public_id)
        peer = self._remember_peer(
            public_id,
            encryptionKey=enc,
            lastAddress=address,
            lastSeen=int(time.time() * 1000),
            lastContactAgeMs=response.get("last_contact_age_ms"),
        )
        return peer

    def _send_presence(self, peer_id: str, address: Address) -> bool:
        if self._udp is None:
            return False
        nonce = str(uuid.uuid4())
        q = self._new_response_queue(nonce)
        try:
            packet = build_device_packet(
                signing_key=self.identity.signing_private,
                public_id=self.public_id,
                message_type="presence-request",
                seq=self._next_seq(),
                request_nonce=nonce,
                fields={"target_id": peer_id},
            )
            self._udp.send(packet, address)
            response = self._wait_for_type(q, ("presence-response",), PRESENCE_TIMEOUT_MS / 1000)
            if response is None:
                return False
            if response.get("public_id") != peer_id or response.get("target_id") != peer_id:
                return False
            return True
        finally:
            self._drop_response_queue(nonce)

    def _handle_presence_request(self, packet: dict[str, Any], source: Address) -> None:
        if self._udp is None:
            return
        target_id = packet.get("target_id")
        nonce = packet.get("request_nonce")
        if target_id != self.public_id or not isinstance(nonce, str):
            return
        if not self._replay.accept(packet["public_id"], int(packet["seq"])):
            return
        if not self.store.mark_seen(packet["message_id"]):
            return
        response = build_device_packet(
            signing_key=self.identity.signing_private,
            public_id=self.public_id,
            message_type="presence-response",
            seq=self._next_seq(),
            request_nonce=nonce,
            fields={"target_id": self.public_id, "subnet": self.subnet or ""},
        )
        try:
            self._udp.send(response, source)
        except OSError:
            pass

    def _handle_presence_response(self, packet: dict[str, Any], source: Address) -> None:
        nonce = packet.get("request_nonce")
        if not isinstance(nonce, str):
            return
        sender = packet.get("public_id")
        if isinstance(sender, str):
            self._remember_peer(sender, lastAddress=format_address(source), lastSeen=int(time.time() * 1000))
        with self._responses_lock:
            q = self._responses.get(nonce)
        if q is not None:
            q.put(packet)

    def _resolve_peer_address(self, peer_id: str) -> tuple[dict[str, Any], Address]:
        peer = self.lookup_peer(peer_id)
        if not isinstance(peer, dict):
            raise EduChatError("peer not found")
        address = peer.get("lastAddress")
        if not isinstance(address, str) or not address:
            raise EduChatError("peer address unknown")
        addr = split_address(address)
        if not self._send_presence(peer_id, addr):
            # try tracker lookup once more for freshness
            peer = self.lookup_peer(peer_id) or peer
            address = peer.get("lastAddress")
            if not isinstance(address, str):
                raise EduChatError("peer unavailable")
            addr = split_address(address)
            if not self._send_presence(peer_id, addr):
                raise EduChatError("peer unavailable")
        self._remember_peer(peer_id, lastAddress=format_address(addr), lastSeen=int(time.time() * 1000))
        return peer, addr

    def start_dm(self, peer_id: str, intro: str = "hi") -> dict[str, Any]:
        peer, addr = self._resolve_peer_address(peer_id)
        if not isinstance(peer.get("encryptionKey"), str):
            enc = peer.get("encryption_key")
            if isinstance(enc, str):
                peer["encryptionKey"] = enc
            else:
                raise EduChatError("peer encryption key missing")
        text = intro.strip() or "hi"
        if len(text.encode("utf-8")) > DM_TEXT_MAX:
            raise EduChatError("intro is too long")
        request_id = str(uuid.uuid4())
        ts = int(time.time() * 1000)
        nonce, ciphertext = self._encrypt_for_peer(peer, message_id=request_id, target_id=peer_id, timestamp_ms=ts, text=text)
        packet = build_device_packet(
            signing_key=self.identity.signing_private,
            public_id=self.public_id,
            message_type="dm-request",
            seq=self._next_seq(),
            message_id=request_id,
            timestamp_ms=ts,
            fields={
                "target_id": peer_id,
                "encryption_key": self.identity.encryption_public_b64,
                "nonce": nonce,
                "ciphertext": ciphertext,
                "display_name": self.display_name,
                "retry_of": None,
            },
        )
        conversation = self.store.upsert_dm_conversation(
            peer_id,
            state="requested",
            requestId=request_id,
            requestExpiresAtMs=ts + DM_REQUEST_TIMEOUT_MS,
            lastMessageAtMs=ts,
        )
        if self._udp is None:
            raise EduChatError("network not ready")
        self._udp.send(packet, addr, limit=DM_PACKET_MAX)
        with self._dm_lock:
            self._dm_pending[request_id] = {"peer_id": peer_id, "addr": format_address(addr), "text": text, "ts": ts}
        threading.Thread(target=self._dm_request_timeout, args=(request_id, peer_id), daemon=True).start()
        return conversation

    def _dm_request_timeout(self, request_id: str, peer_id: str) -> None:
        time.sleep(DM_REQUEST_TIMEOUT_MS / 1000)
        conv = self.store.conversation_for_peer(peer_id)
        if not conv:
            return
        if conv.get("state") == "requested" and conv.get("requestId") == request_id:
            self.store.upsert_dm_conversation(peer_id, state="unavailable", requestId=None)

    def _handle_dm_request(self, packet: dict[str, Any], source: Address) -> None:
        if not self._replay.accept(packet["public_id"], int(packet["seq"])):
            return
        if self.store.has_seen(packet["message_id"]):
            return
        if packet.get("target_id") != self.public_id:
            return
        sender_id = require_str(packet.get("public_id"), "public_id")
        sender_enc = require_str(packet.get("encryption_key"), "encryption_key")
        self._remember_peer(sender_id, encryptionKey=sender_enc, lastAddress=format_address(source), displayName=packet.get("display_name"), lastSeen=int(time.time() * 1000))
        try:
            text = self._decrypt_from_peer(packet)
        except Exception:
            return
        # Auto-accept for this minimal online-only implementation.
        conv = self.store.conversation_for_peer(sender_id)
        now = int(time.time() * 1000)
        if conv and conv.get("state") == "active":
            pass
        else:
            self.store.upsert_dm_conversation(sender_id, state="active", requestId=None, lastMessageAtMs=now)
        self._send_dm_response(packet, accepted=True, reason="")
        # Store intro as a message.
        msg = {
            "id": packet["message_id"],
            "conversationId": dm_conversation_id(sender_id),
            "senderId": sender_id,
            "senderName": packet.get("display_name") or sender_id[:12],
            "content": text,
            "timestampMs": require_int(packet.get("timestamp_ms"), "timestamp_ms", 1),
            "senderSeq": int(packet["seq"]),
            "direction": "in",
            "state": "delivered",
            "isOutgoing": False,
        }
        if self.store.add_message(msg):
            self._emit_message(msg)

    def _send_dm_response(self, request_packet: dict[str, Any], *, accepted: bool, reason: str) -> None:
        if self._udp is None:
            return
        peer_id = require_str(request_packet.get("public_id"), "public_id")
        peer = self.store.get_peer(peer_id) or {}
        if not isinstance(peer.get("encryptionKey"), str):
            return
        request_id = require_str(request_packet.get("message_id"), "message_id")
        ts = int(time.time() * 1000)
        msg_id = str(uuid.uuid4())
        nonce, ciphertext = self._encrypt_for_peer(peer, message_id=msg_id, target_id=peer_id, timestamp_ms=ts, text=reason[:DM_TEXT_MAX])
        packet = build_device_packet(
            signing_key=self.identity.signing_private,
            public_id=self.public_id,
            message_type="dm-response",
            seq=self._next_seq(),
            message_id=msg_id,
            timestamp_ms=ts,
            fields={
                "target_id": peer_id,
                "encryption_key": self.identity.encryption_public_b64,
                "nonce": nonce,
                "ciphertext": ciphertext,
                "display_name": self.display_name,
                "request_message_id": request_id,
                "accepted": accepted,
            },
        )
        addr = peer.get("lastAddress")
        if isinstance(addr, str):
            try:
                self._udp.send(packet, split_address(addr), limit=DM_PACKET_MAX)
            except Exception:
                pass

    def _handle_dm_response(self, packet: dict[str, Any], source: Address) -> None:
        if not self._replay.accept(packet["public_id"], int(packet["seq"])):
            return
        if self.store.has_seen(packet["message_id"]):
            return
        if packet.get("target_id") != self.public_id:
            return
        sender_id = require_str(packet.get("public_id"), "public_id")
        req_id = packet.get("request_message_id")
        conv = self.store.conversation_for_peer(sender_id)
        if not conv or conv.get("requestId") != req_id or conv.get("state") != "requested":
            return
        accepted = packet.get("accepted") is True
        if accepted:
            self.store.upsert_dm_conversation(sender_id, state="active", requestId=None, lastMessageAtMs=int(time.time() * 1000))
        else:
            self.store.upsert_dm_conversation(sender_id, state="declined", requestId=None)
        with self._dm_lock:
            self._dm_pending.pop(req_id, None) if isinstance(req_id, str) else None

    def send_dm_message(self, peer_id: str, text: str) -> dict[str, Any]:
        conv = self.store.conversation_for_peer(peer_id)
        if not conv or conv.get("state") != "active":
            # try to start DM first
            conv = self.start_dm(peer_id, text)
            # mark as pending message; the intro carried the text
            msg = {
                "id": conv.get("requestId") or str(uuid.uuid4()),
                "conversationId": dm_conversation_id(peer_id),
                "senderId": self.public_id,
                "senderName": self.display_name,
                "content": text,
                "timestampMs": int(time.time() * 1000),
                "senderSeq": self.identity.seq,
                "direction": "out",
                "state": "sent",
                "isOutgoing": True,
            }
            self.store.add_message(msg)
            self._emit_message(msg)
            return msg

        peer, addr = self._resolve_peer_address(peer_id)
        if len(text.encode("utf-8")) > DM_TEXT_MAX:
            raise EduChatError("DM text too long")
        ts = int(time.time() * 1000)
        msg_id = str(uuid.uuid4())
        nonce, ciphertext = self._encrypt_for_peer(peer, message_id=msg_id, target_id=peer_id, timestamp_ms=ts, text=text)
        packet = build_device_packet(
            signing_key=self.identity.signing_private,
            public_id=self.public_id,
            message_type="dm-message",
            seq=self._next_seq(),
            message_id=msg_id,
            timestamp_ms=ts,
            fields={
                "target_id": peer_id,
                "encryption_key": self.identity.encryption_public_b64,
                "nonce": nonce,
                "ciphertext": ciphertext,
                "display_name": self.display_name,
            },
        )
        if self._udp is None:
            raise EduChatError("network not ready")
        self._udp.send(packet, addr, limit=DM_PACKET_MAX)
        msg = {
            "id": msg_id,
            "conversationId": dm_conversation_id(peer_id),
            "senderId": self.public_id,
            "senderName": self.display_name,
            "content": text,
            "timestampMs": ts,
            "senderSeq": packet["seq"],
            "direction": "out",
            "state": "sent",
            "isOutgoing": True,
        }
        self.store.add_message(msg)
        self._emit_message(msg)
        # ack timeout
        def _ack_timeout() -> None:
            time.sleep(DM_ACK_TIMEOUT_MS / 1000)
            current = self.store.message_by_id(msg_id)
            if current and current.get("state") == "sent":
                self.store.update_message_state(msg_id, "failed")
        threading.Thread(target=_ack_timeout, daemon=True).start()
        return msg

    def _handle_dm_message(self, packet: dict[str, Any], source: Address) -> None:
        if not self._replay.accept(packet["public_id"], int(packet["seq"])):
            return
        if self.store.has_seen(packet["message_id"]):
            return
        if packet.get("target_id") != self.public_id:
            return
        sender_id = require_str(packet.get("public_id"), "public_id")
        conv = self.store.conversation_for_peer(sender_id)
        if not conv or conv.get("state") != "active":
            return
        try:
            text = self._decrypt_from_peer(packet)
        except Exception:
            return
        ts = require_int(packet.get("timestamp_ms"), "timestamp_ms", 1)
        msg = {
            "id": packet["message_id"],
            "conversationId": dm_conversation_id(sender_id),
            "senderId": sender_id,
            "senderName": packet.get("display_name") or sender_id[:12],
            "content": text,
            "timestampMs": ts,
            "senderSeq": int(packet["seq"]),
            "direction": "in",
            "state": "delivered",
            "isOutgoing": False,
        }
        if self.store.add_message(msg):
            self._emit_message(msg)
        # ack
        if self._udp is not None:
            ack = build_device_packet(
                signing_key=self.identity.signing_private,
                public_id=self.public_id,
                message_type="dm-ack",
                seq=self._next_seq(),
                fields={"target_id": sender_id, "ack_message_id": packet["message_id"]},
            )
            try:
                self._udp.send(ack, source)
            except OSError:
                pass

    def _handle_dm_ack(self, packet: dict[str, Any], source: Address) -> None:
        if not self._replay.accept(packet["public_id"], int(packet["seq"])):
            return
        if self.store.has_seen(packet["message_id"]):
            return
        if packet.get("target_id") != self.public_id:
            return
        ack_id = packet.get("ack_message_id")
        if not isinstance(ack_id, str):
            return
        msg = self.store.message_by_id(ack_id)
        if not msg:
            return
        # only original sender accepts ack from intended recipient
        if msg.get("senderId") != self.public_id:
            return
        # ensure ack comes from the DM peer (best effort)
        peer_id = msg.get("conversationId", "").removeprefix("dm:")
        if peer_id and packet.get("public_id") != peer_id:
            return
        if msg.get("state") in ("sent", "failed"):
            self.store.update_message_state(ack_id, "delivered")

    # ------------------------------------------------------------------
    # File transfer (online-only, over active DM)
    # ------------------------------------------------------------------
    def send_file_offer(self, peer_id: str, path: str) -> dict[str, Any]:
        import hashlib, mimetypes, os
        conv = self.store.conversation_for_peer(peer_id)
        if not conv or conv.get("state") != "active":
            raise EduChatError("DM must be active before sending files")
        peer, addr = self._resolve_peer_address(peer_id)
        file_path = Path(path).expanduser()
        data = file_path.read_bytes()
        if len(data) > FILE_MAX_BYTES:
            raise EduChatError("file is too large (max 200 MB)")
        digest = hashlib.sha256(data).hexdigest()
        offer = {
            "file_id": str(uuid.uuid4()),
            "name": file_path.name[:255],
            "size": len(data),
            "mime": mimetypes.guess_type(file_path.name)[0] or "application/octet-stream",
            "sha256": digest,
            "expires_at_ms": int(time.time() * 1000) + FILE_OFFER_TTL_MS,
            "path": str(file_path),
            "peer_id": peer_id,
        }
        packet = build_device_packet(
            signing_key=self.identity.signing_private,
            public_id=self.public_id,
            message_type="file-offer",
            seq=self._next_seq(),
            fields={
                "target_id": peer_id,
                "file_id": offer["file_id"],
                "name": offer["name"],
                "size": offer["size"],
                "mime": offer["mime"],
                "sha256": offer["sha256"],
                "expires_at_ms": offer["expires_at_ms"],
            },
        )
        if self._udp is None:
            raise EduChatError("network not ready")
        self._udp.send(packet, addr)
        with self._file_lock:
            self._file_offers[offer["file_id"]] = {**offer, "direction": "out", "state": "offered"}
        return offer

    def _handle_file_offer(self, packet: dict[str, Any], source: Address) -> None:
        if not self._replay.accept(packet["public_id"], int(packet["seq"])):
            return
        if self.store.has_seen(packet["message_id"]):
            return
        if packet.get("target_id") != self.public_id:
            return
        sender_id = require_str(packet.get("public_id"), "public_id")
        conv = self.store.conversation_for_peer(sender_id)
        if not conv or conv.get("state") != "active":
            return
        name = require_str(packet.get("name"), "name")
        size = require_int(packet.get("size"), "size", 0)
        if size > FILE_MAX_BYTES or len(name.encode("utf-8")) > 255:
            return
        offer = {
            "file_id": require_str(packet.get("file_id"), "file_id"),
            "name": name,
            "size": size,
            "mime": require_str(packet.get("mime"), "mime"),
            "sha256": require_str(packet.get("sha256"), "sha256"),
            "expires_at_ms": require_int(packet.get("expires_at_ms"), "expires_at_ms", 1),
            "peer_id": sender_id,
            "address": format_address(source),
            "tcp_port": require_int(packet.get("tcp_port"), "tcp_port", 1, 65535) if isinstance(packet.get("tcp_port"), int) else self.tcp_port,
            "direction": "in",
            "state": "offered",
        }
        with self._file_lock:
            self._file_offers[offer["file_id"]] = offer
        # auto-accept for minimal online-only flow
        self.accept_file_offer(offer["file_id"])

    def accept_file_offer(self, file_id: str) -> None:
        with self._file_lock:
            offer = self._file_offers.get(file_id)
        if not offer or offer.get("direction") != "in":
            return
        peer_id = offer["peer_id"]
        addr = split_address(offer["address"])
        packet = build_device_packet(
            signing_key=self.identity.signing_private,
            public_id=self.public_id,
            message_type="file-accept",
            seq=self._next_seq(),
            fields={"target_id": peer_id, "file_id": file_id, "tcp_port": self.tcp_port},
        )
        if self._udp is None:
            return
        self._udp.send(packet, addr)
        with self._file_lock:
            offer["state"] = "accepted"

    def decline_file_offer(self, file_id: str) -> None:
        with self._file_lock:
            offer = self._file_offers.get(file_id)
        if not offer or offer.get("direction") != "in":
            return
        peer_id = offer["peer_id"]
        addr = split_address(offer["address"])
        packet = build_device_packet(
            signing_key=self.identity.signing_private,
            public_id=self.public_id,
            message_type="file-decline",
            seq=self._next_seq(),
            fields={"target_id": peer_id, "file_id": file_id},
        )
        if self._udp is None:
            return
        self._udp.send(packet, addr)
        with self._file_lock:
            offer["state"] = "declined"

    def _handle_file_accept(self, packet: dict[str, Any], source: Address) -> None:
        if not self._replay.accept(packet["public_id"], int(packet["seq"])):
            return
        if self.store.has_seen(packet["message_id"]):
            return
        if packet.get("target_id") != self.public_id:
            return
        file_id = packet.get("file_id")
        if not isinstance(file_id, str):
            return
        with self._file_lock:
            offer = self._file_offers.get(file_id)
        if not offer or offer.get("direction") != "out" or offer.get("state") != "offered":
            return
        if packet.get("public_id") != offer.get("peer_id"):
            return
        with self._file_lock:
            offer["state"] = "accepted"
        peer_port = int(packet.get("tcp_port") or self.tcp_port)
        threading.Thread(
            target=self._send_file_transfer, args=(offer, source, peer_port), daemon=True
        ).start()

    def _handle_file_decline(self, packet: dict[str, Any], source: Address) -> None:
        if not self._replay.accept(packet["public_id"], int(packet["seq"])):
            return
        if self.store.has_seen(packet["message_id"]):
            return
        file_id = packet.get("file_id")
        if isinstance(file_id, str):
            with self._file_lock:
                offer = self._file_offers.get(file_id)
                if offer and offer.get("direction") == "out":
                    offer["state"] = "declined"

    def _send_file_transfer(self, offer: dict[str, Any], source: Address, peer_port: int) -> None:
        import socket as _socket, hashlib
        path = Path(offer["path"])
        try:
            data = path.read_bytes()
        except OSError:
            return
        header = build_device_packet(
            signing_key=self.identity.signing_private,
            public_id=self.public_id,
            message_type="file-transfer",
            seq=self._next_seq(),
            fields={
                "target_id": offer["peer_id"],
                "file_id": offer["file_id"],
                "name": offer["name"],
                "size": len(data),
                "mime": offer["mime"],
                "sha256": offer["sha256"],
                "payload_size": len(data),
            },
        )
        try:
            with _socket.create_connection((source[0], peer_port), timeout=10) as sock:
                send_frame(sock, header)
                sock.sendall(data)
        except OSError:
            with self._file_lock:
                offer["state"] = "failed"
            return
        with self._file_lock:
            offer["state"] = "sent"
