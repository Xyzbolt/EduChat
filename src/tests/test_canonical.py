"""Canonical JSON, signature, and size-limit tests."""

from __future__ import annotations

import unittest

from educhat import crypto
from educhat.canonical import (
    CanonicalJSONError,
    dumps,
    loads,
    validate_datagram_size,
    validate_group_fields,
)
from educhat.constants import GROUP_MESSAGE_MAX, GROUP_TEXT_MAX, MAX_UDP_DATAGRAM
from educhat.envelope import build_device_packet, packet_size


class CanonicalJSONTests(unittest.TestCase):
    def test_sorts_keys_recursively(self) -> None:
        value = {"b": 1, "a": {"d": [3, 2], "c": "x"}}
        self.assertEqual(dumps(value), '{"a":{"c":"x","d":[3,2]},"b":1}')

    def test_escapes_only_required_characters(self) -> None:
        value = {'quote"': 'back\\slash\nslash/é'}
        self.assertEqual(
            dumps(value),
            '{"quote\\"":"back\\\\slash\\u000aslash/é"}',
        )

    def test_rejects_floats(self) -> None:
        with self.assertRaises(CanonicalJSONError):
            dumps({"value": 1.5})

    def test_rejects_float_parsing(self) -> None:
        with self.assertRaises(CanonicalJSONError):
            loads('{"value":1.5}')

    def test_rejects_duplicate_keys(self) -> None:
        with self.assertRaises(CanonicalJSONError):
            loads('{"value":1,"value":2}')

    def test_round_trip(self) -> None:
        value = {"a": [1, True, None, "é\n"], "b": {"c": -7}}
        self.assertEqual(loads(dumps(value)), value)


class SignatureTests(unittest.TestCase):
    def test_sign_and_verify(self) -> None:
        keypair = crypto.generate_signing_keypair()
        message = b'{"a":1}'
        signature = crypto.sign(keypair.private, message)
        self.assertTrue(crypto.verify(keypair.public, message, signature))
        self.assertFalse(crypto.verify(keypair.public, b'{"a":2}', signature))

    def test_packet_signature_covers_every_other_field(self) -> None:
        keypair = crypto.generate_signing_keypair()
        public_id = crypto.b64encode(keypair.public)
        packet = build_device_packet(
            signing_key=keypair.private,
            public_id=public_id,
            message_type="group-message",
            seq=1,
            fields={"channel": "vlan", "display_name": "Amina", "message": "hello"},
        )
        tampered = dict(packet)
        tampered["message"] = "goodbye"
        from educhat.envelope import verify_device_packet

        self.assertTrue(verify_device_packet(packet))
        self.assertFalse(verify_device_packet(tampered))


class SizeLimitTests(unittest.TestCase):
    def _packet(self, text: str, name: str = "n" * 32) -> dict:
        keypair = crypto.generate_signing_keypair()
        return build_device_packet(
            signing_key=keypair.private,
            public_id=crypto.b64encode(keypair.public),
            message_type="group-message",
            seq=1,
            fields={"channel": "vlan", "display_name": name, "message": text},
        )

    def test_maximum_plain_group_message_fits(self) -> None:
        packet = self._packet("a" * GROUP_TEXT_MAX)
        self.assertLessEqual(packet_size(packet), GROUP_MESSAGE_MAX)
        validate_group_fields(packet["display_name"], packet["message"], packet_size(packet))

    def test_escaping_can_push_a_group_message_over_the_limit(self) -> None:
        packet = self._packet('"' * GROUP_TEXT_MAX)
        with self.assertRaises(CanonicalJSONError):
            validate_group_fields(
                packet["display_name"], packet["message"], packet_size(packet)
            )

    def test_control_characters_are_rejected_in_names(self) -> None:
        packet = self._packet("hello", name="bad\nname")
        with self.assertRaises(CanonicalJSONError):
            validate_group_fields(
                packet["display_name"], packet["message"], packet_size(packet)
            )

    def test_oversized_datagram_is_rejected(self) -> None:
        packet = self._packet("a" * (MAX_UDP_DATAGRAM + 100))
        with self.assertRaises(CanonicalJSONError):
            validate_datagram_size(packet)


if __name__ == "__main__":
    unittest.main()
