"""Device and tracker packet envelopes, signing, and verification."""

from __future__ import annotations

import time
import uuid
from typing import Any

from . import crypto
from .canonical import (
    CanonicalJSONError,
    dump_bytes,
    loads_object,
    require_int,
    require_str,
)
from .constants import APPLICATION, MAX_UDP_DATAGRAM, WIRE_VERSION

RESERVED_DEVICE_FIELDS = {
    "application",
    "version",
    "message_type",
    "message_id",
    "public_id",
    "timestamp_ms",
    "seq",
    "request_nonce",
    "signature",
}
RESERVED_TRACKER_FIELDS = {
    "application",
    "version",
    "message_type",
    "message_id",
    "public_id",
    "request_nonce",
    "signature",
}


def new_message_id() -> str:
    return str(uuid.uuid4())


def now_ms() -> int:
    return int(time.time() * 1000)


def _check_common(packet: dict[str, Any]) -> None:
    if packet.get("application") != APPLICATION:
        raise CanonicalJSONError("application must be 'educhat'")
    require_int(packet.get("version"), "version", WIRE_VERSION, WIRE_VERSION)
    require_str(packet.get("message_type"), "message_type", allow_empty=False)
    require_str(packet.get("message_id"), "message_id", allow_empty=False)
    require_str(packet.get("public_id"), "public_id", allow_empty=False)
    require_str(packet.get("signature"), "signature", allow_empty=False)


def _signature_base(packet: dict[str, Any]) -> bytes:
    unsigned = {key: value for key, value in packet.items() if key != "signature"}
    return dump_bytes(unsigned)


def build_device_packet(
    *,
    signing_key: bytes,
    public_id: str,
    message_type: str,
    seq: int,
    fields: dict[str, Any] | None = None,
    timestamp_ms: int | None = None,
    message_id: str | None = None,
    request_nonce: str | None = None,
) -> dict[str, Any]:
    packet: dict[str, Any] = {
        "application": APPLICATION,
        "version": WIRE_VERSION,
        "message_type": message_type,
        "message_id": message_id or new_message_id(),
        "public_id": public_id,
        "timestamp_ms": now_ms() if timestamp_ms is None else timestamp_ms,
        "seq": seq,
    }
    if fields:
        clash = RESERVED_DEVICE_FIELDS.intersection(fields)
        if clash:
            raise CanonicalJSONError(f"fields cannot replace reserved keys: {sorted(clash)}")
        packet.update(fields)
    if request_nonce is not None:
        packet["request_nonce"] = request_nonce
    packet["signature"] = crypto.b64encode(crypto.sign(signing_key, dump_bytes(packet)))
    return packet


def build_tracker_packet(
    *,
    signing_key: bytes,
    public_id: str,
    message_type: str,
    fields: dict[str, Any] | None = None,
    message_id: str | None = None,
    request_nonce: str | None = None,
) -> dict[str, Any]:
    packet: dict[str, Any] = {
        "application": APPLICATION,
        "version": WIRE_VERSION,
        "message_type": message_type,
        "message_id": message_id or new_message_id(),
        "public_id": public_id,
    }
    if fields:
        clash = RESERVED_TRACKER_FIELDS.intersection(fields)
        if clash:
            raise CanonicalJSONError(f"fields cannot replace reserved keys: {sorted(clash)}")
        packet.update(fields)
    if request_nonce is not None:
        packet["request_nonce"] = request_nonce
    packet["signature"] = crypto.b64encode(crypto.sign(signing_key, dump_bytes(packet)))
    return packet


def _verified_public_id(packet: dict[str, Any], expected_public_id: str | None) -> str:
    _check_common(packet)
    public_id = packet["public_id"]
    if expected_public_id is not None and public_id != expected_public_id:
        raise CanonicalJSONError("packet came from an unexpected public ID")
    public_key = crypto.decode_key(public_id)
    signature = crypto.b64decode(packet["signature"])
    if not crypto.verify(public_key, _signature_base(packet), signature):
        raise CanonicalJSONError("signature verification failed")
    return public_id


def validate_device_packet(packet: Any, expected_public_id: str | None = None) -> str:
    """Validate and verify a device packet, returning its public ID."""
    if not isinstance(packet, dict):
        raise CanonicalJSONError("packet must be an object")
    public_id = _verified_public_id(packet, expected_public_id)
    require_int(packet.get("timestamp_ms"), "timestamp_ms", 0)
    require_int(packet.get("seq"), "seq", 1, 0xFFFFFFFF)
    if "request_nonce" in packet:
        require_str(packet["request_nonce"], "request_nonce", allow_empty=False)
    return public_id


def validate_tracker_packet(packet: Any, tracker_public_id: str) -> str:
    """Validate and verify a tracker packet against the pinned tracker key."""
    if not isinstance(packet, dict):
        raise CanonicalJSONError("packet must be an object")
    return _verified_public_id(packet, tracker_public_id)


def verify_device_packet(packet: Any, expected_public_id: str | None = None) -> bool:
    try:
        validate_device_packet(packet, expected_public_id)
        return True
    except (CanonicalJSONError, crypto.CryptoError, ValueError):
        return False


def verify_tracker_packet(packet: Any, tracker_public_id: str) -> bool:
    try:
        validate_tracker_packet(packet, tracker_public_id)
        return True
    except (CanonicalJSONError, crypto.CryptoError, ValueError):
        return False


def decode_datagram(data: bytes) -> dict[str, Any]:
    if len(data) > MAX_UDP_DATAGRAM:
        raise CanonicalJSONError("datagram exceeds 1200 bytes")
    return loads_object(data)


def encode_packet(packet: dict[str, Any], limit: int | None = None) -> bytes:
    encoded = dump_bytes(packet)
    if limit is not None and len(encoded) > limit:
        raise CanonicalJSONError(
            f"serialized packet is {len(encoded)} bytes; the limit is {limit}"
        )
    return encoded


def packet_size(packet: dict[str, Any]) -> int:
    return len(dump_bytes(packet))


def validate_group_message(packet: dict[str, Any]) -> str:
    """Validate the fields unique to a group-message after signature checks."""
    channel = require_str(packet.get("channel"), "channel")
    if channel not in ("vlan", "university"):
        raise CanonicalJSONError("channel must be 'vlan' or 'university'")
    require_str(packet.get("display_name"), "display_name")
    require_str(packet.get("message"), "message")
    return channel


__all__ = [
    "build_device_packet",
    "build_tracker_packet",
    "decode_datagram",
    "encode_packet",
    "new_message_id",
    "now_ms",
    "packet_size",
    "validate_device_packet",
    "validate_group_message",
    "validate_tracker_packet",
    "verify_device_packet",
    "verify_tracker_packet",
]
