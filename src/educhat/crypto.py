"""Ed25519 identity keys and X25519/XChaCha20-Poly1305 DM encryption.

``cryptography`` supplies Ed25519, X25519, HKDF-SHA256, and the IETF
ChaCha20-Poly1305 primitive. The XChaCha construction is HChaCha20 followed by
ChaCha20-Poly1305 with a 12-byte nonce, exactly as specified in
build/packets.md and build/client.md.
"""

from __future__ import annotations

import base64
import binascii
import os
import struct
from dataclasses import dataclass

from cryptography.exceptions import InvalidSignature, InvalidTag
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey
from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey, X25519PublicKey
from cryptography.hazmat.primitives.ciphers.aead import ChaCha20Poly1305
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

PRIVATE_KEY_BYTES = 32
PUBLIC_KEY_BYTES = 32
NONCE_BYTES = 24
DM_KEY_BYTES = 32
DM_INFO = b"educhat-dm-v1"

_SIGMA = (0x61707865, 0x3320646E, 0x79622D32, 0x6B206574)


class CryptoError(ValueError):
    """Raised for malformed keys, nonces, signatures, or ciphertext."""


@dataclass(frozen=True)
class KeyPair:
    private: bytes
    public: bytes

    @property
    def public_b64(self) -> str:
        return b64encode(self.public)


def b64encode(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


def b64decode(value: str) -> bytes:
    if not isinstance(value, str):
        raise CryptoError("base64 value must be a string")
    try:
        return base64.b64decode(value.encode("ascii"), validate=True)
    except (UnicodeEncodeError, binascii.Error) as exc:
        raise CryptoError("invalid base64 value") from exc


def decode_key(value: str, size: int = PUBLIC_KEY_BYTES) -> bytes:
    raw = b64decode(value)
    if len(raw) != size:
        raise CryptoError(f"key must be {size} bytes")
    return raw


def generate_signing_keypair() -> KeyPair:
    private = Ed25519PrivateKey.generate()
    private_bytes = private.private_bytes(
        encoding=serialization.Encoding.Raw,
        format=serialization.PrivateFormat.Raw,
        encryption_algorithm=serialization.NoEncryption(),
    )
    public_bytes = private.public_key().public_bytes(
        encoding=serialization.Encoding.Raw,
        format=serialization.PublicFormat.Raw,
    )
    return KeyPair(private_bytes, public_bytes)


def generate_encryption_keypair() -> KeyPair:
    private = X25519PrivateKey.generate()
    private_bytes = private.private_bytes(
        encoding=serialization.Encoding.Raw,
        format=serialization.PrivateFormat.Raw,
        encryption_algorithm=serialization.NoEncryption(),
    )
    public_bytes = private.public_key().public_bytes(
        encoding=serialization.Encoding.Raw,
        format=serialization.PublicFormat.Raw,
    )
    return KeyPair(private_bytes, public_bytes)


def signing_public_key(private: bytes) -> bytes:
    if len(private) != PRIVATE_KEY_BYTES:
        raise CryptoError("Ed25519 private key must be 32 bytes")
    return (
        Ed25519PrivateKey.from_private_bytes(private)
        .public_key()
        .public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    )


def encryption_public_key(private: bytes) -> bytes:
    if len(private) != PRIVATE_KEY_BYTES:
        raise CryptoError("X25519 private key must be 32 bytes")
    return (
        X25519PrivateKey.from_private_bytes(private)
        .public_key()
        .public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    )


def sign(private: bytes, message: bytes) -> bytes:
    if len(private) != PRIVATE_KEY_BYTES:
        raise CryptoError("Ed25519 private key must be 32 bytes")
    return Ed25519PrivateKey.from_private_bytes(private).sign(message)


def verify(public: bytes, message: bytes, signature: bytes) -> bool:
    if len(public) != PUBLIC_KEY_BYTES or len(signature) != 64:
        return False
    try:
        Ed25519PublicKey.from_public_bytes(public).verify(signature, message)
        return True
    except (InvalidSignature, ValueError):
        return False


def shared_secret(private: bytes, peer_public: bytes) -> bytes:
    if len(private) != PRIVATE_KEY_BYTES or len(peer_public) != PUBLIC_KEY_BYTES:
        raise CryptoError("X25519 keys must be 32 bytes")
    try:
        return X25519PrivateKey.from_private_bytes(private).exchange(
            X25519PublicKey.from_public_bytes(peer_public)
        )
    except ValueError as exc:
        raise CryptoError("invalid X25519 public key") from exc


def hkdf_sha256(secret: bytes, salt: bytes, info: bytes, length: int = DM_KEY_BYTES) -> bytes:
    return HKDF(
        algorithm=hashes.SHA256(),
        length=length,
        salt=salt,
        info=info,
    ).derive(secret)


def derive_dm_key(
    private: bytes,
    peer_public: bytes,
    public_id_a: str,
    public_id_b: str,
) -> bytes:
    """Derive the DM key shared by two identities."""
    secret = shared_secret(private, peer_public)
    ordered = sorted((public_id_a, public_id_b))
    salt = (ordered[0] + ordered[1]).encode("utf-8")
    return hkdf_sha256(secret, salt, DM_INFO)


def dm_aad(message_id: str, public_id: str, target_id: str, timestamp_ms: int) -> bytes:
    return f"{message_id} | {public_id} | {target_id} | {timestamp_ms}".encode("utf-8")


def _rotate_left(value: int, count: int) -> int:
    return ((value << count) & 0xFFFFFFFF) | (value >> (32 - count))


def _quarter_round(state: list[int], a: int, b: int, c: int, d: int) -> None:
    state[a] = (state[a] + state[b]) & 0xFFFFFFFF
    state[d] = _rotate_left(state[d] ^ state[a], 16)
    state[c] = (state[c] + state[d]) & 0xFFFFFFFF
    state[b] = _rotate_left(state[b] ^ state[c], 12)
    state[a] = (state[a] + state[b]) & 0xFFFFFFFF
    state[d] = _rotate_left(state[d] ^ state[a], 8)
    state[c] = (state[c] + state[d]) & 0xFFFFFFFF
    state[b] = _rotate_left(state[b] ^ state[c], 7)


def random_nonce() -> bytes:
    return os.urandom(NONCE_BYTES)


def hchacha20(key: bytes, nonce: bytes) -> bytes:
    """HChaCha20: the XChaCha subkey derivation function."""
    if len(key) != 32 or len(nonce) != 16:
        raise CryptoError("HChaCha20 requires a 32-byte key and a 16-byte nonce")
    state = list(_SIGMA)
    state.extend(struct.unpack("<8I", key))
    state.extend(struct.unpack("<4I", nonce))
    for _ in range(10):
        _quarter_round(state, 0, 4, 8, 12)
        _quarter_round(state, 1, 5, 9, 13)
        _quarter_round(state, 2, 6, 10, 14)
        _quarter_round(state, 3, 7, 11, 15)
        _quarter_round(state, 0, 5, 10, 15)
        _quarter_round(state, 1, 6, 11, 12)
        _quarter_round(state, 2, 7, 8, 13)
        _quarter_round(state, 3, 4, 9, 14)
    return struct.pack("<8I", *(state[0:4] + state[12:16]))


class XChaCha20Poly1305:
    """XChaCha20-Poly1305 with 24-byte nonces."""

    @staticmethod
    def encrypt(key: bytes, nonce: bytes, plaintext: bytes, associated_data: bytes = b"") -> bytes:
        if len(key) != 32:
            raise CryptoError("XChaCha20-Poly1305 key must be 32 bytes")
        if len(nonce) != NONCE_BYTES:
            raise CryptoError("XChaCha20-Poly1305 nonce must be 24 bytes")
        subkey = hchacha20(key, nonce[:16])
        ietf_nonce = b"\x00\x00\x00\x00" + nonce[16:]
        return ChaCha20Poly1305(subkey).encrypt(ietf_nonce, plaintext, associated_data)

    @staticmethod
    def decrypt(key: bytes, nonce: bytes, ciphertext: bytes, associated_data: bytes = b"") -> bytes:
        if len(key) != 32:
            raise CryptoError("XChaCha20-Poly1305 key must be 32 bytes")
        if len(nonce) != NONCE_BYTES:
            raise CryptoError("XChaCha20-Poly1305 nonce must be 24 bytes")
        subkey = hchacha20(key, nonce[:16])
        ietf_nonce = b"\x00\x00\x00\x00" + nonce[16:]
        try:
            return ChaCha20Poly1305(subkey).decrypt(ietf_nonce, ciphertext, associated_data)
        except InvalidTag as exc:
            raise CryptoError("ciphertext authentication failed") from exc
