"""Canonical serialization and hashing for AER-1 receipts.

The serialization implemented here is the one draft-zambo-aer1-26 specifies:
member names sorted by Unicode code point at every object level, no
whitespace outside strings, and the string escaping of Section 7.1, which the
draft states matches the output of Python's json.dumps with
ensure_ascii=True. No Unicode normalization is applied at any point
(Section 4): visually identical strings with different UTF-8 byte sequences
are different payloads and hash differently, by design.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import json


def canonical_json(obj) -> bytes:
    """Serialize a JSON value to the canonical bytes defined by AER-1."""
    text = json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    return text.encode("utf-8")


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_tag(data: bytes) -> str:
    """A SHA-256 digest in the AER-1 spelling: "sha256:" plus lowercase hex."""
    return "sha256:" + sha256_hex(data)


def canonical_b64(data: bytes) -> str:
    """RFC 4648 base64 with standard padding (zero pad bits), as Section 4 requires."""
    return base64.b64encode(data).decode("ascii")


def is_canonical_b64(value) -> bool:
    """True only for the canonical base64 spelling of its decoded bytes.

    A spelling that decodes to the same bytes but is not the canonical
    spelling (non-zero pad bits, missing padding, stray whitespace) is not
    the canonical encoding, and a verifier must reject it (Section 4).
    """
    if not isinstance(value, str) or not value:
        return False
    try:
        decoded = base64.b64decode(value, validate=True)
    except (binascii.Error, ValueError):
        return False
    return canonical_b64(decoded) == value


def decode_b64(value: str) -> bytes:
    return base64.b64decode(value, validate=True)
