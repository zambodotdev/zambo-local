"""The optional Zambo anchor leg. Off by default.

When the operator turns it on (ZAMBO_LOCAL_ANCHOR=1 and a Zambo access key
in ZAMBO_API_KEY or ZAMBO_LOCAL_ANCHOR_KEY), the wrapper runs one Zambo
job whose call carries the argument the live Zambo tool schema defines
for exactly this purpose:

  local_receipt_hash: the local receipt's SHA-256 digest (its
  output_hash, in the "sha256:"-prefixed form the field accepts;
  pattern ^(sha256:)?[a-fA-F0-9]{64}$, maxLength 71).

The served field description states the semantics, and this leg claims
nothing beyond them: "Optional caller-reported local AER-1 receipt
SHA-256. With an active Zambo key, the exact supplied digest is bound
into this Zambo receipt's committed result and exposed on its public
receipt. This records a cross-reference; Zambo does not validate or
authenticate the local receipt."

So the anchor is a cross-reference, and the binding into the Zambo
receipt's committed result is what makes the cross-reference
tamper-evident: change the local receipt afterwards and its digest no
longer matches the digest the Zambo receipt committed to. Zambo does not
validate or authenticate the local receipt, and the anchor does not
upgrade it into a Zambo-issued receipt.

Only the digest (as the field) and the local receipt id (in the job's
need text) leave the machine: never the prompt, never the output, never
the receipt body.

Transport follows the live endpoint's rules, verified first-hand: one
JSON-RPC request per HTTP exchange (batch requests are rejected), and
the session id issued by the initialize exchange is carried on the
following exchanges.

The leg never blocks local operation. Any failure is recorded on the
receipt as an anchor with status "failed" and the local receipt stands
on its own.

Status: the field contract was verified first-hand against the live
Zambo MCP tools/list on 2026-12-26 (the field is served across the tool
list with the pattern and description above). The keyed live round trip
has NOT been run: no active Zambo key was available to the build (the
standing key on file is trial-expired). The leg is unit-tested against a
local stub of the MCP endpoint speaking the same per-exchange protocol.
The README states the same limitation.
"""

from __future__ import annotations

import json
import os
import re
import urllib.request

from .receipt import now_ts

ANCHOR_SCHEMA_VERSION = "zambo-local-anchor/1"
DEFAULT_ENDPOINT = "https://zambo.dev/mcp"
DEFAULT_TOOL = "zambo_universal"

_HASH_RE = re.compile(r"^(sha256:)?[a-fA-F0-9]{64}$")
_RUN_ID = re.compile(r"/run/([0-9a-fA-F-]{8,})")
_UUID = re.compile(
    r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b"
)

RELATIONSHIP = (
    "caller-reported cross-reference: with an active Zambo key, the exact "
    "supplied digest is bound into the Zambo receipt's committed result "
    "and exposed on its public receipt; Zambo does not validate or "
    "authenticate the local receipt"
)


def anchor_enabled() -> bool:
    return os.environ.get("ZAMBO_LOCAL_ANCHOR", "").strip() in ("1", "true", "yes")


def anchor_key() -> str | None:
    return os.environ.get("ZAMBO_API_KEY") or os.environ.get(
        "ZAMBO_LOCAL_ANCHOR_KEY"
    )


def make_anchor(endpoint: str = DEFAULT_ENDPOINT, tool: str = DEFAULT_TOOL,
                timeout: float = 30.0):
    """Return a callable(receipt) -> anchor dict, or None when not configured."""
    if not anchor_enabled():
        return None
    key = anchor_key()
    if not key:
        return None

    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def _post(payload: dict, session_id: str | None):
        body = json.dumps(payload).encode("utf-8")
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
            "Authorization": f"Bearer {key}",
        }
        if session_id:
            headers["Mcp-Session-Id"] = session_id
        request = urllib.request.Request(
            endpoint, data=body, headers=headers, method="POST"
        )
        with opener.open(request, timeout=timeout) as response:
            raw = response.read().decode("utf-8", errors="replace")
            return response.status, response.headers.get("Mcp-Session-Id"), raw

    def _failed(detail: str, digest: str | None = None) -> dict:
        result = {
            "schema_version": ANCHOR_SCHEMA_VERSION,
            "status": "failed",
            "detail": detail,
            "relationship": RELATIONSHIP,
            "anchored_at": now_ts(),
        }
        if digest:
            result["local_receipt_hash"] = digest
        return result

    def _anchor(receipt: dict) -> dict:
        digest = receipt.get("output_hash") or ""
        if not _HASH_RE.match(digest) or len(digest) > 71:
            return _failed(
                "the local receipt's output_hash does not match the "
                "local_receipt_hash field pattern; nothing was sent"
            )
        need = (
            "Anchor job for a local AER-1 receipt. This call carries the "
            "local_receipt_hash argument: a caller-reported cross-reference "
            f"to AER-1 receipt {receipt['id']}, issued on the operator's "
            "local machine by zambo-local. This job's receipt is the "
            "Zambo-side counterpart for that cross-reference."
        )
        try:
            _, session_id, _ = _post(
                {
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "initialize",
                    "params": {
                        "protocolVersion": "2025-03-26",
                        "capabilities": {},
                        "clientInfo": {"name": "zambo-local", "version": "0.1.1"},
                    },
                },
                None,
            )
            _post(
                {"jsonrpc": "2.0", "method": "notifications/initialized"},
                session_id,
            )
            _, _, raw = _post(
                {
                    "jsonrpc": "2.0",
                    "id": 2,
                    "method": "tools/call",
                    "params": {
                        "name": tool,
                        "arguments": {"need": need, "local_receipt_hash": digest},
                    },
                },
                session_id,
            )
        except Exception as exc:
            return _failed(f"anchor request failed: {exc}", digest)
        match = _RUN_ID.search(raw) or _UUID.search(raw)
        if match:
            zambo_receipt_id = (
                match.group(1) if match.lastindex else match.group(0)
            )
            return {
                "schema_version": ANCHOR_SCHEMA_VERSION,
                "status": "recorded",
                "zambo_receipt_id": zambo_receipt_id,
                "anchored_receipt_id": receipt["id"],
                "local_receipt_hash": digest,
                "relationship": RELATIONSHIP,
                "anchored_at": now_ts(),
            }
        return _failed(
            "the Zambo job answered without a receipt id the anchor leg "
            "could record",
            digest,
        )

    return _anchor
