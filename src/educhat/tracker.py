"""Python tracker: RAM-only registry, challenge registration, lookup, election.

The wire contract is build/packets.md and build/tracker.md. The tracker never
persists protocol state. The only file it writes is its provisioned signing
key, which is read once at boot.
"""

from __future__ import annotations

import argparse
import copy
import ipaddress
import json
import os
import queue
import random
import threading
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from . import crypto
from .canonical import CanonicalJSONError, dump_bytes, require_int, require_str
from .constants import (
    CHALLENGE_SLOTS,
    CHALLENGE_TTL_MS,
    MAP_RECENT_WINDOW_MS,
    MAX_SUBNETS,
    RATE_LIMIT_PPS,
    REGISTRY_CAPACITY,
    SUPERNODE_MAX_CANDIDATES,
    SUPERNODE_OFFER_TIMEOUT_MS,
    SUPERNODE_PROBE_TIMEOUT_MS,
    SUPERNODE_UPDATE_ENTRIES_PER_CHUNK,
    SUPERNODE_UPDATE_GAP_MS,
    TRACKER_RESET_GAP_MS,
    TRACKER_RESET_REPEATS,
    UDP_CHAT_PORT,
    UDP_TRACKER_PORT,
)
from .envelope import (
    build_tracker_packet,
    decode_datagram,
    validate_device_packet,
    verify_device_packet,
)
from .network import Address, NetworkInfo, UdpEndpoint, discover_network, format_address
from .paths import tracker_identity_path, tracker_public_key_path

MONOTONIC = time.monotonic
REGISTRY_FULL_RETRY_MS = 30_000


class TrackerError(RuntimeError):
    """Raised when a tracker request is invalid and must be dropped."""


class RegistryFull(TrackerError):
    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


@dataclass
class DeviceRecord:
    public_id: str
    signing_key: bytes
    encryption_key: bytes
    ip: str
    port: int
    subnet: str
    prefix: int
    is_supernode: bool
    first_seq: int
    last_seq: int
    last_contact_ms: int

    @property
    def address(self) -> str:
        return format_address((self.ip, self.port))


@dataclass
class Challenge:
    challenge: str
    public_id: str
    request_nonce: str
    source_ip: str
    expires_at_ms: int
    used: bool = False
    fingerprint: tuple[str, str, int, str] | None = None
    cached_response: dict[str, Any] | None = None


@dataclass
class Election:
    subnet: str
    suspect_id: str
    map_epoch: int
    waiters: list[tuple[Address, str]] = field(default_factory=list)
    candidates: list[str] = field(default_factory=list)
    offer_nonce: str | None = None
    offer_candidate: str | None = None
    offer_result: tuple[str, str] | None = None
    done: threading.Event = field(default_factory=threading.Event)


def _now_ms(clock: Callable[[], float] | None = None) -> int:
    return int((clock or MONOTONIC)() * 1000)


def _host_bits_clear(subnet: ipaddress.IPv4Network) -> bool:
    return int(subnet.network_address) & ((1 << (32 - subnet.prefixlen)) - 1) == 0


def validate_subnet_claim(source_ip: str, subnet_text: str, prefix: int) -> ipaddress.IPv4Network:
    """Validate the claimed subnet against the packet's source address."""
    if isinstance(prefix, bool) or not isinstance(prefix, int) or prefix < 8 or prefix > 30:
        raise TrackerError("prefix must be between 8 and 30")
    try:
        network = ipaddress.IPv4Network(f"{subnet_text}/{prefix}", strict=True)
        source = ipaddress.IPv4Address(source_ip)
    except (ipaddress.AddressValueError, ipaddress.NetmaskValueError, ValueError) as exc:
        raise TrackerError("invalid subnet claim") from exc
    if not _host_bits_clear(network):
        raise TrackerError("subnet has host bits set")
    if source not in network:
        raise TrackerError("source address is outside the claimed subnet")
    if (
        source.is_unspecified
        or source.is_loopback
        or source.is_link_local
        or source.is_multicast
        or source.is_reserved
    ):
        raise TrackerError("source address is not usable")
    if (
        network.network_address.is_unspecified
        or network.network_address.is_loopback
        or network.network_address.is_link_local
        or network.network_address.is_multicast
        or network.network_address.is_reserved
    ):
        raise TrackerError("subnet is not usable")
    return network


class TrackerState:
    """Protocol state without sockets. Safe to use from several threads."""

    def __init__(
        self,
        signing_key: bytes,
        public_id: str,
        *,
        boot_id: int | None = None,
        capacity: int = REGISTRY_CAPACITY,
        max_subnets: int = MAX_SUBNETS,
        clock: Callable[[], float] | None = None,
    ) -> None:
        self.signing_key = signing_key
        self.public_id = public_id
        self.boot_id = boot_id or random.randint(1, 0xFFFFFFFF)
        self.capacity = capacity
        self.max_subnets = max_subnets
        self.map_epoch = 1
        self.clock = clock or MONOTONIC
        self.records: dict[str, DeviceRecord] = {}
        self.subnet_map: dict[str, str] = {}
        self.challenges: dict[str, Challenge] = {}
        self.last_checks: dict[str, int] = {}
        self.elections: dict[str, Election] = {}
        self._first_seq = 0
        self.lock = threading.RLock()

    # -- helpers ----------------------------------------------------------
    def now_ms(self) -> int:
        return _now_ms(self.clock)

    def _new_packet(self, message_type: str, fields: dict[str, Any], request_nonce: str | None = None) -> dict[str, Any]:
        return build_tracker_packet(
            signing_key=self.signing_key,
            public_id=self.public_id,
            message_type=message_type,
            fields=fields,
            request_nonce=request_nonce,
        )

    def _local_supernode(self, subnet: str | None) -> dict[str, Any] | None:
        if not subnet:
            return None
        supernode_id = self.subnet_map.get(subnet)
        if supernode_id is None:
            return None
        record = self.records.get(supernode_id)
        if record is None:
            return None
        return {"public_id": record.public_id, "address": record.address}

    def _prune_challenges(self) -> None:
        now = self.now_ms()
        expired = [key for key, challenge in self.challenges.items() if challenge.expires_at_ms <= now]
        for key in expired:
            del self.challenges[key]

    def _check_capacity(self) -> None:
        if len(self.records) < self.capacity:
            return
        evictable = [
            record for record in self.records.values() if not record.is_supernode
        ]
        if not evictable:
            raise RegistryFull("arena-full")
        victim = min(evictable, key=lambda record: record.last_contact_ms)
        del self.records[victim.public_id]

    def _check_subnet_limit(self, subnet: str) -> None:
        if subnet not in self.subnet_map and len(self.subnet_map) >= self.max_subnets:
            raise RegistryFull("subnet-limit")

    def _registry_full_packet(self, request_nonce: str, reason: str) -> dict[str, Any]:
        return self._new_packet(
            "registry-full",
            {
                "reason": reason,
                "retry_after_ms": REGISTRY_FULL_RETRY_MS,
                "registry_capacity": self.capacity,
                "registry_used": len(self.records),
                "tracker_boot_id": self.boot_id,
            },
            request_nonce=request_nonce,
        )

    # -- registration -----------------------------------------------------
    def register_request(self, packet: dict[str, Any], source: Address) -> dict[str, Any]:
        with self.lock:
            public_id = validate_device_packet(packet)
            if not public_id:
                raise TrackerError("invalid connection-request")
            if packet.get("message_type") != "connection-request":
                raise TrackerError("unexpected packet type")
            request_nonce = require_str(packet.get("request_nonce"), "request_nonce", allow_empty=False)
            self._prune_challenges()
            if len(self.challenges) >= CHALLENGE_SLOTS:
                oldest = next(iter(self.challenges))
                del self.challenges[oldest]
            raw_challenge = os.urandom(16)
            challenge_b64 = crypto.b64encode(raw_challenge)
            self.challenges[challenge_b64] = Challenge(
                challenge=challenge_b64,
                public_id=public_id,
                request_nonce=request_nonce,
                source_ip=source[0],
                expires_at_ms=self.now_ms() + CHALLENGE_TTL_MS,
            )
            return self._new_packet(
                "connection-challenge",
                {
                    "challenge": challenge_b64,
                    "tracker_boot_id": self.boot_id,
                    "map_epoch": self.map_epoch,
                    "expires_in_ms": CHALLENGE_TTL_MS,
                },
                request_nonce=request_nonce,
            )

    def register_confirm(self, packet: dict[str, Any], source: Address) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        with self.lock:
            public_id = validate_device_packet(packet)
            if not public_id:
                raise TrackerError("invalid connection-confirm")
            if packet.get("message_type") != "connection-confirm":
                raise TrackerError("unexpected packet type")
            request_nonce = require_str(packet.get("request_nonce"), "request_nonce", allow_empty=False)
            challenge_value = require_str(packet.get("challenge"), "challenge", allow_empty=False)
            challenge = self.challenges.get(challenge_value)
            if challenge is None or challenge.expires_at_ms <= self.now_ms():
                raise TrackerError("challenge is missing or expired")
            if challenge.public_id != public_id:
                raise TrackerError("challenge belongs to another public ID")
            if challenge.source_ip != source[0] or challenge.request_nonce != request_nonce:
                raise TrackerError("challenge source or nonce mismatch")

            seq = require_int(packet.get("seq"), "seq", 1, 0xFFFFFFFF)
            fingerprint = (public_id, challenge_value, seq, source[0])
            if challenge.used:
                if (
                    challenge.fingerprint == fingerprint
                    and challenge.cached_response is not None
                    and challenge.source_ip == source[0]
                ):
                    return copy.deepcopy(challenge.cached_response), []
                raise TrackerError("challenge has already been used")

            encryption_key_b64 = require_str(packet.get("encryption_key"), "encryption_key")
            encryption_key = crypto.decode_key(encryption_key_b64)
            subnet_text = require_str(packet.get("subnet"), "subnet", allow_empty=False)
            prefix = require_int(packet.get("prefix"), "prefix", 8, 30)
            listen_port = require_int(packet.get("listen_port"), "listen_port", 1, 65535)
            if listen_port != source[1]:
                raise TrackerError("listen_port must match the source port")
            network = validate_subnet_claim(source[0], subnet_text, prefix)
            subnet = str(network.network_address)

            existing = self.records.get(public_id)
            if existing is not None and seq <= existing.last_seq:
                raise TrackerError("registration seq must increase")

            try:
                self._check_capacity()
                self._check_subnet_limit(subnet)
            except RegistryFull as full:
                response = self._registry_full_packet(request_nonce, full.reason)
                challenge.used = True
                challenge.fingerprint = fingerprint
                challenge.cached_response = copy.deepcopy(response)
                return response, []

            if existing is None:
                self._first_seq += 1
                first_seq = self._first_seq
            else:
                first_seq = existing.first_seq

            if (
                existing is not None
                and existing.is_supernode
                and existing.subnet != subnet
                and self.subnet_map.get(existing.subnet) == public_id
            ):
                del self.subnet_map[existing.subnet]
                self.map_epoch += 1

            if subnet in self.subnet_map:
                is_supernode = self.subnet_map[subnet] == public_id
            elif subnet in self.elections:
                is_supernode = False
            else:
                self.subnet_map[subnet] = public_id
                self.map_epoch += 1
                is_supernode = True

            record = DeviceRecord(
                public_id=public_id,
                signing_key=crypto.b64decode(public_id),
                encryption_key=encryption_key,
                ip=source[0],
                port=listen_port,
                subnet=subnet,
                prefix=prefix,
                is_supernode=is_supernode,
                first_seq=first_seq,
                last_seq=seq,
                last_contact_ms=self.now_ms(),
            )
            self.records[public_id] = record
            if is_supernode:
                self.subnet_map[subnet] = public_id
            elif self.subnet_map.get(subnet) == public_id:
                del self.subnet_map[subnet]

            response = self._new_packet(
                "connection-response",
                {
                    "role": "supernode" if is_supernode else "user",
                    "subnet": subnet,
                    "local_supernode": self._local_supernode(subnet),
                    "map_epoch": self.map_epoch,
                    "tracker_boot_id": self.boot_id,
                    "registry_capacity": self.capacity,
                    "registry_used": len(self.records),
                },
                request_nonce=request_nonce,
            )
            challenge.used = True
            challenge.fingerprint = fingerprint
            challenge.cached_response = copy.deepcopy(response)

            updates: list[dict[str, Any]] = []
            if is_supernode:
                updates = self.build_map_updates("initial")
            return response, updates

    # -- lookup -----------------------------------------------------------
    def lookup(self, packet: dict[str, Any], source: Address) -> dict[str, Any]:
        with self.lock:
            public_id = validate_device_packet(packet)
            if not public_id:
                raise TrackerError("invalid lookup-request")
            if packet.get("message_type") != "lookup-request":
                raise TrackerError("unexpected packet type")
            request_nonce = require_str(packet.get("request_nonce"), "request_nonce", allow_empty=False)
            target_id = require_str(packet.get("target_id"), "target_id", allow_empty=False)
            requester = self.records.get(public_id)
            if requester is not None:
                requester.last_contact_ms = self.now_ms()
            target = self.records.get(target_id)
            fields: dict[str, Any] = {
                "tracker_boot_id": self.boot_id,
                "found": target is not None,
                "map_epoch": self.map_epoch,
                "local_supernode": self._local_supernode(requester.subnet if requester else None),
            }
            if target is not None:
                fields.update(
                    {
                        "target_id": target.public_id,
                        "encryption_key": crypto.b64encode(target.encryption_key),
                        "address": target.address,
                        "subnet": target.subnet,
                        "is_supernode": target.is_supernode,
                        "last_contact_age_ms": max(0, self.now_ms() - target.last_contact_ms),
                    }
                )
            return self._new_packet("lookup-response", fields, request_nonce=request_nonce)

    # -- map --------------------------------------------------------------
    def map_entries(self) -> dict[str, dict[str, str]]:
        entries: dict[str, dict[str, str]] = {}
        for subnet, public_id in self.subnet_map.items():
            record = self.records.get(public_id)
            if record is not None:
                entries[subnet] = {"public_id": public_id, "address": record.address}
        return entries

    def build_map_updates(
        self,
        reason: str,
        *,
        subnet: str = "*",
        entries: dict[str, dict[str, str]] | None = None,
        request_nonce: str | None = None,
        update_id: str | None = None,
    ) -> list[dict[str, Any]]:
        with self.lock:
            selected = self.map_entries() if entries is None else entries
            items = sorted(selected.items())
            chunks = [
                dict(items[index : index + SUPERNODE_UPDATE_ENTRIES_PER_CHUNK])
                for index in range(0, len(items), SUPERNODE_UPDATE_ENTRIES_PER_CHUNK)
            ]
            if not chunks:
                chunks = [{}]
            shared_update_id = update_id or str(uuid.uuid4())
            packets: list[dict[str, Any]] = []
            for index, chunk in enumerate(chunks):
                fields: dict[str, Any] = {
                    "update_id": shared_update_id,
                    "tracker_boot_id": self.boot_id,
                    "map_epoch": self.map_epoch,
                    "subnet": subnet,
                    "entries": chunk,
                    "chunk_index": index,
                    "chunk_count": len(chunks),
                    "reason": reason,
                }
                packets.append(
                    self._new_packet(
                        "supernode-update",
                        fields,
                        request_nonce=request_nonce,
                    )
                )
            return packets

    def map_request(self, packet: dict[str, Any], source: Address) -> list[dict[str, Any]]:
        with self.lock:
            public_id = validate_device_packet(packet)
            if not public_id:
                raise TrackerError("invalid map-request")
            if packet.get("message_type") != "map-request":
                raise TrackerError("unexpected packet type")
            record = self.records.get(public_id)
            if record is None or not record.is_supernode:
                raise TrackerError("map-request requires a registered supernode")
            request_nonce = require_str(packet.get("request_nonce"), "request_nonce", allow_empty=False)
            return self.build_map_updates("map-request", request_nonce=request_nonce)

    # -- supernode check and election ------------------------------------
    def check_precheck(self, packet: dict[str, Any], source: Address) -> DeviceRecord:
        with self.lock:
            requester_id = validate_device_packet(packet)
            if not requester_id:
                raise TrackerError("invalid supernode-check")
            if packet.get("message_type") != "supernode-check":
                raise TrackerError("unexpected packet type")
            supernode_id = require_str(packet.get("supernode_id"), "supernode_id", allow_empty=False)
            reason = require_str(packet.get("reason"), "reason", allow_empty=False)
            if reason not in ("relay-timeout", "history-timeout"):
                raise TrackerError("invalid check reason")
            require_str(packet.get("request_nonce"), "request_nonce", allow_empty=False)
            requester = self.records.get(requester_id)
            suspect = self.records.get(supernode_id)
            if requester is None or suspect is None:
                raise TrackerError("check requires registered devices")
            if not suspect.is_supernode or requester.subnet != suspect.subnet:
                raise TrackerError("suspect is not this subnet's supernode")
            if self.subnet_map.get(requester.subnet) != supernode_id:
                raise TrackerError("suspect is not the current supernode")
            now = self.now_ms()
            previous = self.last_checks.get(requester_id, 0)
            if now - previous < 10_000:
                raise TrackerError("check rate limit")
            self.last_checks[requester_id] = now
            requester.last_contact_ms = now
            return suspect

    def check_response(
        self,
        supernode_id: str,
        request_nonce: str,
        *,
        alive: bool,
    ) -> dict[str, Any]:
        with self.lock:
            record = self.records.get(supernode_id)
            subnet = record.subnet if record else None
            return self._new_packet(
                "supernode-check-response",
                {
                    "alive": alive,
                    "supernode_id": supernode_id,
                    "map_epoch": self.map_epoch,
                    "local_supernode": self._local_supernode(subnet) if alive else None,
                    "tracker_boot_id": self.boot_id,
                },
                request_nonce=request_nonce,
            )

    def begin_election(self, subnet: str, suspect_id: str) -> Election:
        with self.lock:
            existing = self.elections.get(subnet)
            if existing is not None:
                return existing
            self.map_epoch += 1
            if self.subnet_map.get(subnet) == suspect_id:
                del self.subnet_map[subnet]
            suspect = self.records.get(suspect_id)
            if suspect is not None:
                suspect.is_supernode = False
            candidate_ids = [
                record.public_id
                for record in self.records.values()
                if record.subnet == subnet
                and not record.is_supernode
                and record.public_id != suspect_id
            ]
            candidate_ids.sort(
                key=lambda public_id: (
                    self.records[public_id].first_seq,
                    self.records[public_id].signing_key,
                )
            )
            election = Election(
                subnet=subnet,
                suspect_id=suspect_id,
                map_epoch=self.map_epoch,
                candidates=candidate_ids[:SUPERNODE_MAX_CANDIDATES],
            )
            self.elections[subnet] = election
            return election

    def accept_candidate(self, packet: dict[str, Any], source: Address) -> Election:
        with self.lock:
            candidate_id = validate_device_packet(packet)
            if not candidate_id:
                raise TrackerError("invalid supernode-accept")
            if packet.get("message_type") != "supernode-accept":
                raise TrackerError("unexpected packet type")
            subnet = require_str(packet.get("subnet"), "subnet", allow_empty=False)
            map_epoch = require_int(packet.get("map_epoch"), "map_epoch", 0)
            request_nonce = require_str(packet.get("request_nonce"), "request_nonce", allow_empty=False)
            election = self.elections.get(subnet)
            if election is None or election.offer_nonce != request_nonce:
                raise TrackerError("no matching offer")
            if election.offer_candidate != candidate_id or map_epoch != election.map_epoch:
                raise TrackerError("accept does not match the active offer")
            record = self.records.get(candidate_id)
            if record is None or record.address != format_address(source):
                raise TrackerError("accept came from the wrong address")
            if record.subnet != subnet:
                raise TrackerError("accept came from the wrong subnet")
            self._finish_election(election, candidate_id)
            return election

    def _finish_election(self, election: Election, public_id: str | None) -> None:
        if public_id is not None:
            record = self.records[public_id]
            record.is_supernode = True
            self.subnet_map[election.subnet] = public_id
        else:
            self.subnet_map.pop(election.subnet, None)
        election.offer_result = (election.subnet, public_id or "")
        election.done.set()
        self.elections.pop(election.subnet, None)

    def fail_election(self, election: Election) -> None:
        with self.lock:
            if election.subnet in self.elections:
                self._finish_election(election, None)

    def probe_response_valid(
        self,
        packet: dict[str, Any],
        expected_public_id: str,
        nonce: str,
    ) -> bool:
        if not verify_device_packet(packet, expected_public_id):
            return False
        if packet.get("message_type") != "supernode-probe-response":
            return False
        if packet.get("request_nonce") != nonce:
            return False
        if packet.get("supernode_id") != expected_public_id:
            return False
        return True

    def recent_devices(self, subnet: str) -> list[DeviceRecord]:
        with self.lock:
            now = self.now_ms()
            result = []
            for record in self.records.values():
                if record.subnet != subnet or record.is_supernode:
                    continue
                if now - record.last_contact_ms <= MAP_RECENT_WINDOW_MS:
                    result.append(record)
            return result

    def supernodes(self) -> list[DeviceRecord]:
        with self.lock:
            return [record for record in self.records.values() if record.is_supernode]

    def snapshot(self) -> dict[str, Any]:
        with self.lock:
            return {
                "boot_id": self.boot_id,
                "map_epoch": self.map_epoch,
                "records": len(self.records),
                "capacity": self.capacity,
                "subnets": dict(self.subnet_map),
            }


# ---------------------------------------------------------------------------
# Network server
# ---------------------------------------------------------------------------

def load_or_create_tracker_key(data_dir: str | Path | None = None) -> tuple[bytes, str]:
    path = tracker_identity_path(data_dir)
    if path.exists():
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            private = crypto.decode_key(data["private"], crypto.PRIVATE_KEY_BYTES)
            public = crypto.signing_public_key(private)
            public_id = crypto.b64encode(public)
            public_path = tracker_public_key_path(data_dir)
            public_path.parent.mkdir(parents=True, exist_ok=True)
            public_path.write_text(public_id, encoding="ascii")
            return private, public_id
        except (OSError, KeyError, ValueError, json.JSONDecodeError, crypto.CryptoError):
            pass
    keypair = crypto.generate_signing_keypair()
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    with open(temporary, "w", encoding="utf-8") as handle:
        json.dump(
            {
                "private": crypto.b64encode(keypair.private),
                "public": crypto.b64encode(keypair.public),
            },
            handle,
            indent=2,
        )
        handle.flush()
        os.fsync(handle.fileno())
    os.chmod(temporary, 0o600)
    os.replace(temporary, path)
    public_path = tracker_public_key_path(data_dir)
    public_path.write_text(crypto.b64encode(keypair.public), encoding="ascii")
    return keypair.private, keypair.public_b64


class TrackerServer:
    def __init__(
        self,
        *,
        data_dir: str | Path | None = None,
        bind: str = "0.0.0.0",
        port: int = UDP_TRACKER_PORT,
        network: NetworkInfo | None = None,
        state: TrackerState | None = None,
        announce: bool = True,
    ) -> None:
        self.data_dir = data_dir
        self.bind = bind
        self.port = port
        self.announce = announce
        self.network = network
        if state is None:
            signing_key, public_id = load_or_create_tracker_key(data_dir)
            state = TrackerState(signing_key, public_id)
        self.state = state
        self.endpoint: UdpEndpoint | None = None
        self._rate: dict[str, tuple[int, int]] = {}
        self._rate_lock = threading.Lock()
        self._probes: dict[str, dict[str, Any]] = {}
        self._probes_lock = threading.Lock()
        self._checks: dict[str, list[tuple[Address, str]]] = {}
        self._checks_lock = threading.Lock()
        self._threads: list[threading.Thread] = []
        self._tx_queue: queue.Queue[tuple[bytes, Address]] = queue.Queue()
        self._tx_stop = threading.Event()

    def start(self) -> None:
        if self.network is None and self.announce:
            try:
                self.network = discover_network()
            except Exception:
                self.network = None
        self.endpoint = UdpEndpoint(self.port, bind=self.bind, broadcast=True)
        self.endpoint.start(self._receive)
        tx_thread = threading.Thread(target=self._tx_loop, name="educhat-tracker-tx", daemon=True)
        tx_thread.start()
        self._threads.append(tx_thread)
        if self.announce:
            threading.Thread(target=self._send_reset, name="educhat-tracker-reset", daemon=True).start()

    def stop(self) -> None:
        self._tx_stop.set()
        if self.endpoint is not None:
            self.endpoint.close()
            self.endpoint = None

    # -- rate limiting ----------------------------------------------------
    def _allow(self, source_ip: str) -> bool:
        now = int(MONOTONIC() * 1000)
        with self._rate_lock:
            window_start, count = self._rate.get(source_ip, (now, 0))
            if now - window_start >= 1000:
                window_start, count = now, 0
            count += 1
            if len(self._rate) >= 512 and source_ip not in self._rate:
                oldest = next(iter(self._rate))
                del self._rate[oldest]
            self._rate[source_ip] = (window_start, count)
            return count <= RATE_LIMIT_PPS

    def _receive(self, data: bytes, source: Address) -> None:
        if not self._allow(source[0]):
            return
        if len(data) > 1200:
            return
        if data == b"WHO_IS_TRACKER?":
            self._reply_tracker_hint(source)
            return
        try:
            packet = decode_datagram(data)
        except Exception:
            return
        message_type = packet.get("message_type")
        if not isinstance(message_type, str):
            return
        try:
            if message_type == "connection-request":
                self._send_packet(self.state.register_request(packet, source), source)
            elif message_type == "connection-confirm":
                response, updates = self.state.register_confirm(packet, source)
                self._send_packet(response, source)
                for update in updates:
                    self._queue_paced(update, source)
                if response.get("role") == "supernode":
                    subnet = response.get("subnet")
                    if isinstance(subnet, str):
                        self._notify_map_change(subnet, "registered", source)
            elif message_type == "lookup-request":
                self._send_packet(self.state.lookup(packet, source), source)
            elif message_type == "map-request":
                for update in self.state.map_request(packet, source):
                    self._queue_paced(update, source)
            elif message_type == "supernode-check":
                threading.Thread(
                    target=self._handle_check,
                    args=(packet, source),
                    name="educhat-supernode-check",
                    daemon=True,
                ).start()
            elif message_type == "supernode-probe-response":
                self._handle_probe_response(packet, source)
            elif message_type == "supernode-accept":
                self.state.accept_candidate(packet, source)
        except (TrackerError, CanonicalJSONError, crypto.CryptoError):
            return

    def _reply_tracker_hint(self, source: Address) -> None:
        if self.network is None:
            return
        if self.endpoint is None:
            return
        self.endpoint.send_bytes(f"TRACKER_IS {self.network.local_ip}".encode("ascii"), source)

    def _send_packet(self, packet: dict[str, Any], address: Address) -> None:
        if self.endpoint is None:
            return
        self.endpoint.send(packet, address)

    def _queue_paced(self, packet: dict[str, Any], address: Address) -> None:
        self._tx_queue.put((dump_bytes(packet), address))

    def _tx_loop(self) -> None:
        while not self._tx_stop.is_set():
            try:
                payload, address = self._tx_queue.get(timeout=0.2)
            except queue.Empty:
                continue
            if self.endpoint is not None:
                try:
                    self.endpoint.send_bytes(payload, address)
                except OSError:
                    pass
            time.sleep(SUPERNODE_UPDATE_GAP_MS / 1000)

    def _send_reset(self) -> None:
        if self.endpoint is None:
            return
        packet = build_tracker_packet(
            signing_key=self.state.signing_key,
            public_id=self.state.public_id,
            message_type="tracker-reset",
            fields={
                "reset_id": str(uuid.uuid4()),
                "tracker_boot_id": self.state.boot_id,
            },
        )
        payload = dump_bytes(packet)
        targets: list[Address] = []
        if self.network is not None:
            targets = [
                (self.network.broadcast, UDP_TRACKER_PORT),
                (self.network.broadcast, UDP_CHAT_PORT),
            ]
        for _ in range(TRACKER_RESET_REPEATS):
            for target in targets:
                try:
                    self.endpoint.send_bytes(payload, target)
                except OSError:
                    pass
            time.sleep(TRACKER_RESET_GAP_MS / 1000)

    # -- supernode checks -------------------------------------------------
    def _handle_check(self, packet: dict[str, Any], source: Address) -> None:
        try:
            suspect = self.state.check_precheck(packet, source)
        except (TrackerError, CanonicalJSONError, crypto.CryptoError):
            return
        subnet = suspect.subnet
        request_nonce = packet["request_nonce"]

        with self.state.lock:
            election = self.state.elections.get(subnet)
        if election is not None:
            self._send_packet(
                self.state.check_response(suspect.public_id, request_nonce, alive=False),
                source,
            )
            return

        with self._checks_lock:
            if subnet in self._checks:
                self._checks[subnet].append((source, request_nonce))
                return
            self._checks[subnet] = [(source, request_nonce)]
            waiters = list(self._checks[subnet])

        probe_nonce = str(uuid.uuid4())
        event = threading.Event()
        with self._probes_lock:
            self._probes[probe_nonce] = {
                "event": event,
                "expected_id": suspect.public_id,
                "expected_address": format_address((suspect.ip, suspect.port)),
                "nonce": probe_nonce,
            }
        try:
            probe = build_tracker_packet(
                signing_key=self.state.signing_key,
                public_id=self.state.public_id,
                message_type="supernode-probe",
                fields={
                    "supernode_id": suspect.public_id,
                    "tracker_boot_id": self.state.boot_id,
                },
                request_nonce=probe_nonce,
            )
            self._send_packet(probe, (suspect.ip, suspect.port))
            answered = event.wait(SUPERNODE_PROBE_TIMEOUT_MS / 1000)
        finally:
            with self._probes_lock:
                self._probes.pop(probe_nonce, None)

        with self._checks_lock:
            waiters = list(self._checks.pop(subnet, waiters))

        if answered:
            for waiter, nonce in waiters:
                self._send_packet(
                    self.state.check_response(suspect.public_id, nonce, alive=True),
                    waiter,
                )
            return

        election = self.state.begin_election(subnet, suspect.public_id)
        for waiter, nonce in waiters:
            self._send_packet(
                self.state.check_response(suspect.public_id, nonce, alive=False),
                waiter,
            )
        self._run_election(election, waiters[0][0] if waiters else source)

    def _handle_probe_response(self, packet: dict[str, Any], source: Address) -> None:
        nonce = packet.get("request_nonce")
        if not isinstance(nonce, str):
            return
        with self._probes_lock:
            entry = self._probes.get(nonce)
        if entry is None:
            return
        expected_id = entry["expected_id"]
        if format_address(source) != entry["expected_address"]:
            return
        if not self.state.probe_response_valid(packet, expected_id, nonce):
            return
        entry["event"].set()

    def _run_election(self, election: Election, requester: Address) -> None:
        for candidate_id in election.candidates:
            with self.state.lock:
                record = self.state.records.get(candidate_id)
            if record is None:
                continue
            nonce = str(uuid.uuid4())
            with self.state.lock:
                election.offer_nonce = nonce
                election.offer_candidate = candidate_id
                election.offer_result = None
                election.done.clear()
            offer = build_tracker_packet(
                signing_key=self.state.signing_key,
                public_id=self.state.public_id,
                message_type="supernode-offer",
                fields={
                    "subnet": election.subnet,
                    "map_epoch": election.map_epoch,
                    "tracker_boot_id": self.state.boot_id,
                },
                request_nonce=nonce,
            )
            self._send_packet(offer, (record.ip, record.port))
            if election.done.wait(SUPERNODE_OFFER_TIMEOUT_MS / 1000):
                break
        with self.state.lock:
            still_active = election.subnet in self.state.elections
        if not still_active:
            self._notify_map_change(election.subnet, "elected", requester)
            return
        self.state.fail_election(election)
        self._notify_map_change(election.subnet, "subnet-empty", requester)

    def _notify_map_change(self, subnet: str, reason: str, requester: Address | None = None) -> None:
        supernodes = self.state.supernodes()
        full_map = self.state.build_map_updates(reason)
        for record in supernodes:
            for packet in full_map:
                self._queue_paced(packet, (record.ip, record.port))
        entry = self.state.map_entries().get(subnet)
        local_entries = {subnet: entry} if entry is not None else {}
        local = self.state.build_map_updates(reason, subnet=subnet, entries=local_entries)
        for record in self.state.recent_devices(subnet):
            for packet in local:
                self._queue_paced(packet, (record.ip, record.port))
        if requester is not None:
            for packet in local:
                self._queue_paced(packet, requester)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run the EduChat tracker")
    parser.add_argument("--bind", default="0.0.0.0", help="bind address")
    parser.add_argument("--port", type=int, default=UDP_TRACKER_PORT, help="tracker UDP port")
    parser.add_argument("--data-dir", default=None, help="application data directory")
    parser.add_argument("--no-announce", action="store_true", help="skip tracker-reset broadcasts")
    args = parser.parse_args(argv)

    server = TrackerServer(
        data_dir=args.data_dir,
        bind=args.bind,
        port=args.port,
        announce=not args.no_announce,
    )
    server.start()
    print(f"tracker running on UDP {args.port}")
    print(f"tracker public key: {server.state.public_id}")
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        print("\nshutting down")
        server.stop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
