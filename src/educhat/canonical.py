"""Canonical JSON for EduChat signatures.

build/packets.md defines the format:

* UTF-8 with no BOM, whitespace, or trailing newline.
* Object keys sorted recursively by Unicode code point.
* Only ``"``, ``\\``, and U+0000..U+001F are escaped. Control characters use
  lowercase ``\\u00xx``. ``/`` and non-ASCII characters stay literal.
* Integers are base ten with no leading zeros. Floats are invalid.
* Booleans and null are lowercase. Arrays keep their order.
"""

from __future__ import annotations

import json
from typing import Any

from .constants import (
    DISPLAY_NAME_MAX,
    GROUP_MESSAGE_MAX,
    GROUP_TEXT_MAX,
    MAX_UDP_DATAGRAM,
)


class CanonicalJSONError(ValueError):
    """Raised when a value cannot be represented as canonical EduChat JSON."""


def _escape_string(value: str) -> str:
    parts = ['"']
    for character in value:
        codepoint = ord(character)
        if character == '"':
            parts.append('\\"')
        elif character == "\\":
            parts.append("\\\\")
        elif codepoint < 0x20:
            parts.append(f"\\u{codepoint:04x}")
        else:
            parts.append(character)
    parts.append('"')
    return "".join(parts)


def dumps(value: Any) -> str:
    """Serialize ``value`` to canonical EduChat JSON."""
    if value is None:
        return "null"
    if value is True:
        return "true"
    if value is False:
        return "false"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        raise CanonicalJSONError("floating-point values are not permitted")
    if isinstance(value, str):
        return _escape_string(value)
    if isinstance(value, list):
        return "[" + ",".join(dumps(item) for item in value) + "]"
    if isinstance(value, dict):
        for key in value:
            if not isinstance(key, str):
                raise CanonicalJSONError("object keys must be strings")
        items = []
        for key in sorted(value):
            items.append(_escape_string(key) + ":" + dumps(value[key]))
        return "{" + ",".join(items) + "}"
    raise CanonicalJSONError(f"unsupported type: {type(value).__name__}")


def dump_bytes(value: Any) -> bytes:
    """Serialize ``value`` to canonical UTF-8 bytes."""
    try:
        return dumps(value).encode("utf-8")
    except UnicodeEncodeError as exc:
        raise CanonicalJSONError("string contains an invalid Unicode code point") from exc


def _reject_float(_value: str) -> Any:
    raise CanonicalJSONError("floating-point values are not permitted")


def _reject_constant(_value: str) -> Any:
    raise CanonicalJSONError("NaN and Infinity are not permitted")


def _pairs_without_duplicates(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise CanonicalJSONError(f"duplicate object key: {key}")
        result[key] = value
    return result


def loads(data: str | bytes) -> Any:
    """Parse JSON, rejecting values the canonical format cannot represent."""
    if isinstance(data, bytes):
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise CanonicalJSONError("payload is not valid UTF-8") from exc
    elif isinstance(data, str):
        text = data
    else:
        raise CanonicalJSONError("payload must be str or bytes")
    try:
        return json.loads(
            text,
            parse_float=_reject_float,
            parse_constant=_reject_constant,
            object_pairs_hook=_pairs_without_duplicates,
        )
    except CanonicalJSONError:
        raise
    except json.JSONDecodeError as exc:
        raise CanonicalJSONError("payload is not valid JSON") from exc


def loads_object(data: str | bytes) -> dict[str, Any]:
    """Parse a JSON object, as every EduChat packet must be."""
    value = loads(data)
    if not isinstance(value, dict):
        raise CanonicalJSONError("packet must be a JSON object")
    return value


def utf8_length(value: str) -> int:
    try:
        return len(value.encode("utf-8"))
    except UnicodeEncodeError as exc:
        raise CanonicalJSONError("string contains an invalid Unicode code point") from exc


def require_utf8_limit(value: Any, limit: int, field: str) -> str:
    if not isinstance(value, str):
        raise CanonicalJSONError(f"{field} must be a string")
    length = utf8_length(value)
    if length > limit:
        raise CanonicalJSONError(f"{field} exceeds {limit} UTF-8 bytes")
    return value


def has_control_characters(value: str) -> bool:
    """True for C0 or C1 controls, which display names and bios reject."""
    return any(ord(character) < 0x20 or 0x7F <= ord(character) <= 0x9F for character in value)


def require_printable(value: Any, limit: int, field: str) -> str:
    text = require_utf8_limit(value, limit, field)
    if has_control_characters(text):
        raise CanonicalJSONError(f"{field} contains control characters")
    return text


def require_int(value: Any, field: str, minimum: int | None = None, maximum: int | None = None) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise CanonicalJSONError(f"{field} must be an integer")
    if minimum is not None and value < minimum:
        raise CanonicalJSONError(f"{field} must be at least {minimum}")
    if maximum is not None and value > maximum:
        raise CanonicalJSONError(f"{field} must be at most {maximum}")
    return value


def require_bool(value: Any, field: str) -> bool:
    if not isinstance(value, bool):
        raise CanonicalJSONError(f"{field} must be a boolean")
    return value


def require_str(value: Any, field: str, *, allow_empty: bool = True) -> str:
    if not isinstance(value, str):
        raise CanonicalJSONError(f"{field} must be a string")
    if not allow_empty and not value:
        raise CanonicalJSONError(f"{field} must not be empty")
    return value


def require_channel(value: Any) -> str:
    channel = require_str(value, "channel")
    if channel not in ("vlan", "university"):
        raise CanonicalJSONError("channel must be 'vlan' or 'university'")
    return channel


def validate_group_fields(display_name: Any, message: Any, serialized_size: int | None = None) -> None:
    require_printable(display_name, DISPLAY_NAME_MAX, "display_name")
    require_utf8_limit(message, GROUP_TEXT_MAX, "message")
    if serialized_size is not None and serialized_size > GROUP_MESSAGE_MAX:
        raise CanonicalJSONError(
            f"serialized group message is {serialized_size} bytes; "
            f"the limit is {GROUP_MESSAGE_MAX}"
        )


def validate_datagram_size(packet: dict[str, Any]) -> int:
    size = len(dump_bytes(packet))
    if size > MAX_UDP_DATAGRAM:
        raise CanonicalJSONError(
            f"datagram is {size} bytes; the limit is {MAX_UDP_DATAGRAM}"
        )
    return size
