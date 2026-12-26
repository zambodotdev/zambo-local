"""The optional Zambo anchor leg. Off by default.

When the operator turns it on (ZAMBO_LOCAL_ANCHOR=1 and a Zambo access key
in ZAMBO_API_KEY or ZAMBO_LOCAL_ANCHOR_KEY), the wrapper records the local
receipt's id and output_hash through one Zambo job over the Zambo MCP
endpoint, so the local receipt also has a Zambo-side counterpart receipt.
Only the receipt id and its output hash leave the machine: never the
prompt, never the output, never the receipt body.

The leg never blocks local operation. Any failure is recorded on the
receipt as an anchor with status "failed" and the local receipt stands on
its own.

Status: built and unit-tested against a local stub of the MCP endpoint.
It has NOT been verified against the live Zambo service (no live access
key was available to the build), and the README says so.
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

_RUN_ID = re.compile(r"/run/([0-9a-fA-F-]{8,})")
_UUID = re.compile(
    r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b"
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

    def _anchor(receipt: dict) -> dict:
        need = (
            "Record an external receipt anchor. An AER-1 receipt was issued "
            "on a local machine by zambo-local. Receipt id: "
            f"{receipt['id']}. Output hash: {receipt['output_hash']}. "
            "Store this reference and return the receipt id of this job."
        )
        messages = [
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {
                    "protocolVersion": "2025-03-26",
                    "capabilities": {},
                    "clientInfo": {"name": "zambo-local", "version": "0.1.0"},
                },
            },
            {"jsonrpc": "2.0", "method": "notifications/initialized"},
            {
                "jsonrpc": "2.0",
                "id": 2,
                "method": "tools/call",
                "params": {"name": tool, "arguments": {"need": need}},
            },
        ]
        body = "\n".join(json.dumps(m) for m in messages).encode("utf-8")
        request = urllib.request.Request(
            endpoint,
            data=body,
            headers={
                "Content-Type": "application/json",
                "Accept": "application/json, text/event-stream",
                "Authorization": f"Bearer {key}",
            },
            method="POST",
        )
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        try:
            with opener.open(request, timeout=timeout) as response:
                raw = response.read().decode("utf-8", errors="replace")
        except Exception as exc:
            return {
                "schema_version": ANCHOR_SCHEMA_VERSION,
                "status": "failed",
                "detail": f"anchor request failed: {exc}",
                "anchored_at": now_ts(),
            }
        zambo_receipt_id = None
        match = _RUN_ID.search(raw) or _UUID.search(raw)
        if match:
            zambo_receipt_id = match.group(1) if match.lastindex else match.group(0)
        if zambo_receipt_id:
            return {
                "schema_version": ANCHOR_SCHEMA_VERSION,
                "status": "recorded",
                "zambo_receipt_id": zambo_receipt_id,
                "anchored_receipt_id": receipt["id"],
                "anchored_output_hash": receipt["output_hash"],
                "anchored_at": now_ts(),
            }
        return {
            "schema_version": ANCHOR_SCHEMA_VERSION,
            "status": "failed",
            "detail": "the Zambo job answered without a receipt id the anchor leg could record",
            "anchored_at": now_ts(),
        }

    return _anchor
