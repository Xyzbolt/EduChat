"""DM cryptography tests for X25519, HKDF, XChaCha20-Poly1305, and the AAD."""

from __future__ import annotations

import unittest

from educhat import crypto


class DMKeyTests(unittest.TestCase):
    def setUp(self) -> None:
        self.alice = crypto.generate_encryption_keypair()
        self.bob = crypto.generate_encryption_keypair()
        self.alice_id = crypto.b64encode(crypto.generate_signing_keypair().public)
        self.bob_id = crypto.b64encode(crypto.generate_signing_keypair().public)

    def test_both_sides_derive_the_same_key(self) -> None:
        alice_key = crypto.derive_dm_key(
            self.alice.private, self.bob.public, self.alice_id, self.bob_id
        )
        bob_key = crypto.derive_dm_key(
            self.bob.private, self.alice.public, self.bob_id, self.alice_id
        )
        self.assertEqual(alice_key, bob_key)
        self.assertEqual(len(alice_key), crypto.DM_KEY_BYTES)

    def test_key_depends_on_the_public_id_pair(self) -> None:
        first = crypto.derive_dm_key(
            self.alice.private, self.bob.public, self.alice_id, self.bob_id
        )
        second = crypto.derive_dm_key(
            self.alice.private,
            self.bob.public,
            self.alice_id,
            crypto.b64encode(b"\x02" * 32),
        )
        self.assertNotEqual(first, second)


class XChaChaTests(unittest.TestCase):
    def setUp(self) -> None:
        self.key = b"\x07" * 32
        self.nonce = b"\x03" * crypto.NONCE_BYTES
        self.aad = crypto.dm_aad("message", "alice", "bob", 1733570000000)

    def test_round_trip(self) -> None:
        plaintext = "Is the lab open?".encode("utf-8")
        ciphertext = crypto.XChaCha20Poly1305.encrypt(
            self.key, self.nonce, plaintext, self.aad
        )
        self.assertNotEqual(ciphertext, plaintext)
        self.assertEqual(
            crypto.XChaCha20Poly1305.decrypt(self.key, self.nonce, ciphertext, self.aad),
            plaintext,
        )

    def test_a_12_byte_nonce_is_rejected(self) -> None:
        with self.assertRaises(crypto.CryptoError):
            crypto.XChaCha20Poly1305.encrypt(self.key, b"\x00" * 12, b"text", self.aad)

    def test_tampered_ciphertext_is_rejected(self) -> None:
        ciphertext = bytearray(
            crypto.XChaCha20Poly1305.encrypt(self.key, self.nonce, b"text", self.aad)
        )
        ciphertext[0] ^= 0x01
        with self.assertRaises(crypto.CryptoError):
            crypto.XChaCha20Poly1305.decrypt(
                self.key, self.nonce, bytes(ciphertext), self.aad
            )

    def test_changed_aad_is_rejected(self) -> None:
        ciphertext = crypto.XChaCha20Poly1305.encrypt(
            self.key, self.nonce, b"text", self.aad
        )
        with self.assertRaises(crypto.CryptoError):
            crypto.XChaCha20Poly1305.decrypt(
                self.key, self.nonce, ciphertext, b"different"
            )

    def test_aad_format(self) -> None:
        self.assertEqual(
            crypto.dm_aad("id", "alice", "bob", 42),
            b"id | alice | bob | 42",
        )


if __name__ == "__main__":
    unittest.main()
