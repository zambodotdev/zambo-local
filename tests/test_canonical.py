"""Conformance of the canonical layer against the published AER-1 kit.

The bound-04 vector below is copied from the open conformance corpus
(kit 1.6.2, base/test-vectors/valid/bound-04.json, served from
https://zambo.dev/aer1/corpus/v1.6.2/). Recomputing its output_hash and
metadata_hash from its own fields, with this package's serializer, must
reproduce the kit's published values exactly.
"""

import base64
import hashlib
import json
import unittest

from zambo_local.canonical import canonical_b64, canonical_json, is_canonical_b64, sha256_tag
from zambo_local.receipt import compute_metadata_hash

BOUND_04 = {
    "id": "294911b8-ac49-4f63-99f4-129a7e6d9c18",
    "receipt_schema_version": "0.4",
    "created_at": "2026-10-08T12:00:00.000Z",
    "tool": {"name": "get_weather", "version": "1.0.0", "scope": "public"},
    "provenance_class": "EXECUTED BY ZAMBO",
    "canonical_bytes": "eyJpbnB1dHMiOnsiY2l0eSI6IkF1c3RpbiJ9LCJpc3N1ZXJfY2xhaW1zIjp7InByb3ZlbmFuY2VfY2xhc3MiOiJFWEVDVVRFRCBCWSBaQU1CTyJ9LCJvdXRwdXRzIjoic3VubnksIDc1RiIsInJlY2VpcHRfc2NoZW1hX3ZlcnNpb24iOiIwLjQiLCJ0b29sIjoiZ2V0X3dlYXRoZXIifQ==",
    "output_hash": "sha256:3f113a9b490bc0b2a22b56a22b48cd9396b2e6a8082824cf56ca85fe53e795d6",
    "metadata_hash": "sha256:0131154d838fbe47bb5f0db3b2c859f93a3ebe0d47ce027a9fdc013d4b4b25fd",
    "verification_status": "verified",
}


class KitVectorTests(unittest.TestCase):
    def test_output_hash_recomputes(self):
        raw = base64.b64decode(BOUND_04["canonical_bytes"])
        self.assertEqual(sha256_tag(raw), BOUND_04["output_hash"])

    def test_metadata_hash_recomputes(self):
        self.assertEqual(compute_metadata_hash(BOUND_04), BOUND_04["metadata_hash"])

    def test_payload_reserializes_to_same_bytes(self):
        raw = base64.b64decode(BOUND_04["canonical_bytes"])
        payload = json.loads(raw.decode("utf-8"))
        self.assertEqual(canonical_json(payload), raw)

    def test_canonical_b64_spelling(self):
        raw = base64.b64decode(BOUND_04["canonical_bytes"])
        self.assertEqual(canonical_b64(raw), BOUND_04["canonical_bytes"])
        self.assertTrue(is_canonical_b64(BOUND_04["canonical_bytes"]))
        # Padding stripped: decodes to the same bytes, not the canonical spelling.
        self.assertFalse(is_canonical_b64(BOUND_04["canonical_bytes"].rstrip("=")))
        # Whitespace anywhere: not canonical.
        self.assertFalse(is_canonical_b64(BOUND_04["canonical_bytes"] + "\n"))


class EscapingTests(unittest.TestCase):
    def test_non_ascii_uses_unicode_escapes(self):
        # Section 7.1 escaping: every code point outside U+0020..U+007E is
        # escaped as \uXXXX with lowercase hex.
        self.assertEqual(canonical_json({"x": "café"}), b'{"x":"caf\\u00e9"}')

    def test_no_unicode_normalization(self):
        # NFC and NFD spellings of the same visible string are different
        # payloads and hash differently (Section 4).
        nfc = "caf\u00e9"        # c, a, f, U+00E9
        nfd = "cafe\u0301"       # c, a, f, e, U+0301 combining acute
        self.assertNotEqual(
            hashlib.sha256(canonical_json({"x": nfc})).hexdigest(),
            hashlib.sha256(canonical_json({"x": nfd})).hexdigest(),
        )

    def test_keys_sorted_at_every_level(self):
        obj = {"b": {"d": 1, "c": 2}, "a": 3}
        self.assertEqual(canonical_json(obj), b'{"a":3,"b":{"c":2,"d":1}}')


if __name__ == "__main__":
    unittest.main()
