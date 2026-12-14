"""Local Ed25519/X25519 identity and the persisted send sequence."""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from . import crypto
from .canonical import CanonicalJSONError, require_printable
from .constants import BIO_MAX, DISPLAY_NAME_MAX
from .paths import identity_path


@dataclass
class Identity:
    signing_private: bytes
    signing_public: bytes
    encryption_private: bytes
    encryption_public: bytes
    public_id: str
    seq: int
    display_name: str
    bio: str = ""

    @classmethod
    def create(cls, display_name: str, bio: str = "") -> "Identity":
        name = require_printable(display_name, DISPLAY_NAME_MAX, "display_name")
        about = require_printable(bio, BIO_MAX, "bio")
        signing = crypto.generate_signing_keypair()
        encryption = crypto.generate_encryption_keypair()
        return cls(
            signing_private=signing.private,
            signing_public=signing.public,
            encryption_private=encryption.private,
            encryption_public=encryption.public,
            public_id=crypto.b64encode(signing.public),
            seq=1,
            display_name=name,
            bio=about,
        )

    @property
    def encryption_public_b64(self) -> str:
        return crypto.b64encode(self.encryption_public)

    def next_seq(self) -> int:
        """Return the next send sequence and persist the following one.

        The stored value is the next unused sequence, so it is always at least
        one and never repeats a value that may already have been sent.
        """
        if self.seq > 0xFFFFFFFF:
            raise OverflowError("the send sequence is exhausted")
        value = self.seq
        self.seq += 1
        return value

    def update_profile(self, display_name: str, bio: str) -> None:
        self.display_name = require_printable(display_name, DISPLAY_NAME_MAX, "display_name")
        self.bio = require_printable(bio, BIO_MAX, "bio")

    def to_dict(self) -> dict[str, Any]:
        return {
            "signing_private": crypto.b64encode(self.signing_private),
            "signing_public": crypto.b64encode(self.signing_public),
            "encryption_private": crypto.b64encode(self.encryption_private),
            "encryption_public": crypto.b64encode(self.encryption_public),
            "public_id": self.public_id,
            "seq": self.seq,
            "display_name": self.display_name,
            "bio": self.bio,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Identity":
        seq = data.get("seq")
        if not isinstance(seq, int) or isinstance(seq, bool) or seq < 1:
            raise CanonicalJSONError("identity is missing a usable seq")
        signing_private = crypto.decode_key(data.get("signing_private"), crypto.PRIVATE_KEY_BYTES)
        encryption_private = crypto.decode_key(
            data.get("encryption_private"), crypto.PRIVATE_KEY_BYTES
        )
        signing_public = crypto.signing_public_key(signing_private)
        encryption_public = crypto.encryption_public_key(encryption_private)
        public_id = crypto.b64encode(signing_public)
        if data.get("public_id") != public_id:
            raise CanonicalJSONError("identity public ID does not match its signing key")
        if data.get("signing_public") != crypto.b64encode(signing_public):
            raise CanonicalJSONError("identity signing key does not match")
        if data.get("encryption_public") != crypto.b64encode(encryption_public):
            raise CanonicalJSONError("identity encryption key does not match")
        return cls(
            signing_private=signing_private,
            signing_public=signing_public,
            encryption_private=encryption_private,
            encryption_public=encryption_public,
            public_id=public_id,
            seq=seq,
            display_name=require_printable(
                data.get("display_name"), DISPLAY_NAME_MAX, "display_name"
            ),
            bio=require_printable(data.get("bio", ""), BIO_MAX, "bio"),
        )


class IdentityStore:
    """Loads and saves the identity file with atomic, owner-only writes."""

    def __init__(self, path: str | Path | None = None) -> None:
        self.path = Path(path) if path is not None else identity_path()

    def exists(self) -> bool:
        return self.path.exists()

    def load(self) -> Identity | None:
        if not self.path.exists():
            return None
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError):
            return None
        if not isinstance(data, dict):
            return None
        try:
            return Identity.from_dict(data)
        except (CanonicalJSONError, crypto.CryptoError, ValueError, TypeError):
            return None

    def create(self, display_name: str, bio: str = "") -> Identity:
        identity = Identity.create(display_name, bio)
        # Persist the next sequence before the first packet is signed.
        self.save(identity)
        return identity

    def load_or_create(self, display_name: str, bio: str = "") -> Identity:
        identity = self.load()
        if identity is not None:
            return identity
        return self.create(display_name, bio)

    def save(self, identity: Identity) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_name(self.path.name + ".tmp")
        payload = json.dumps(identity.to_dict(), indent=2, sort_keys=True)
        with open(temporary, "w", encoding="utf-8") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(temporary, 0o600)
        os.replace(temporary, self.path)
