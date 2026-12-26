"""Building AER-1 receipt records for local model calls.

The record shape follows draft-zambo-aer1-26:

* the interoperable core of Section 3 (id, receipt_schema_version,
  created_at, tool, provenance_class, canonical_bytes, output_hash,
  metadata_hash, verification_status),
* the canonical metadata block of Section 3.1, bound by metadata_hash,
* the optional input commitment of Section 3.3 (input_hash),
* the execution context of Section 3.2 (which model, which source system,
  which framework), surfaced as producer-asserted context,
* the negative record of Section 3.4 (what was not checked, what was not run).

The canonical payload committed by output_hash follows the kit's 0.4
profile: {"inputs", "issuer_claims", "model_digest", "outputs",
"receipt_schema_version", "tool"} serialized as canonical bytes. The model
digest sits inside the committed payload, not only in the asserted context,
so the binding between the receipt and the exact model build is itself
covered by the output commitment.

Provenance class: Section 5 states that the first class label names the
recording system and that another implementation substitutes its own system
name in that position. The recording system here is zambo-local: it placed
the call and recorded the returned result, so the class is
"EXECUTED BY ZAMBO-LOCAL". It is never "EXECUTED BY ZAMBO": Zambo did not
run the call and did not issue the receipt. The issuer is the local
operator, the machine owner.
"""

from __future__ import annotations

import re
import uuid
from datetime import datetime, timezone

from .canonical import canonical_b64, canonical_json, sha256_tag

RECEIPT_SCHEMA_VERSION = "0.4"
PROVENANCE_CLASS = "EXECUTED BY ZAMBO-LOCAL"
TOOL_SCOPE = "local"

_RFC3339_MS = re.compile(
    r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}Z$"
)


def format_ts(dt: datetime) -> str:
    """RFC 3339 timestamp with millisecond precision and a Z suffix."""
    dt = dt.astimezone(timezone.utc)
    return dt.strftime("%Y-%m-%dT%H:%M:%S.") + f"{dt.microsecond // 1000:03d}Z"


def now_ts() -> str:
    return format_ts(datetime.now(timezone.utc))


def parse_ts_strict(value):
    """Parse an AER-1 timestamp, rejecting impossible dates and leap seconds.

    Returns a datetime on success, None on any defect: wrong shape,
    lowercase t/z, a seconds value of 60, or a date that does not exist
    (February 30). Section 3 and Section 6 require these rejections.
    """
    if not isinstance(value, str) or not _RFC3339_MS.match(value):
        return None
    try:
        return datetime.strptime(value, "%Y-%m-%dT%H:%M:%S.%fZ").replace(
            tzinfo=timezone.utc
        )
    except ValueError:
        return None


def new_receipt_id() -> str:
    return str(uuid.uuid4())


def is_valid_receipt_id(value) -> bool:
    if not isinstance(value, str):
        return False
    try:
        parsed = uuid.UUID(value)
    except (ValueError, AttributeError, TypeError):
        return False
    # Lowercase canonical spelling, and never the nil UUID.
    return str(parsed) == value and parsed.int != 0


def metadata_block(receipt) -> dict:
    """The canonical metadata block of Section 3.1, exactly six members."""
    tool = receipt["tool"]
    return {
        "created_at": receipt["created_at"],
        "id": receipt["id"],
        "output_hash": receipt["output_hash"],
        "provenance_class": receipt["provenance_class"],
        "receipt_schema_version": receipt["receipt_schema_version"],
        "tool": {
            "name": tool["name"],
            "scope": tool["scope"],
            "version": tool["version"],
        },
    }


def compute_metadata_hash(receipt) -> str:
    return sha256_tag(canonical_json(metadata_block(receipt)))


def input_hash_for(request_payload) -> str:
    """Section 3.3 input commitment under zambo-local's published byte layout.

    Layout: the exact bytes of the HTTP request body sent to the model
    server, which the wrapper constructs as the canonical serialization
    (Section 7.1) of the request payload object. A verifier reproduces the
    layout from the "inputs" member of the canonical payload using the
    same serialization.
    """
    return sha256_tag(canonical_json(request_payload))


def default_negative_record(
    model_digest_known: bool,
    anchor_state: str,
    extra_not_checked: list | None = None,
) -> dict:
    not_checked = [
        "output correctness: a receipt proves the saved result was not "
        "changed after the fact; it never proves the model's answer was right",
        "model weights authenticity: the recorded digest is the manifest "
        "digest the local model server reported; the weights file on disk "
        "was not independently hashed by zambo-local",
        "server identity: the wrapper trusts the model server answering at "
        "the configured endpoint",
        "sampling reproducibility: generation used the runtime's sampling; "
        "the same prompt can produce different output on a later run",
    ]
    if not model_digest_known:
        not_checked.append(
            "model digest: the model server did not report a manifest "
            "digest for this model, so no digest is bound in this receipt"
        )
    not_run = [
        "no digital signature was produced or checked: AER-1 core "
        "verification is a SHA-256 commitment check, not a signature check",
    ]
    if anchor_state == "off":
        not_run.append(
            "no Zambo anchor was created: the optional anchor leg was off "
            "for this call"
        )
    elif anchor_state == "failed":
        not_run.append(
            "the Zambo anchor leg was attempted and did not complete; the "
            "local receipt stands on its own"
        )
    # anchor_state == "attempted": the anchor member on the record itself
    # states the outcome, so no not_run entry is added.
    if extra_not_checked:
        not_checked.extend(extra_not_checked)
    return {"not_checked": not_checked, "not_run": not_run}


def build_receipt(
    *,
    tool_name: str,
    tool_version: str,
    request_payload,
    request_body: bytes,
    outputs,
    started_at: str,
    completed_at: str,
    step_status: str = "success",
    model_name: str | None = None,
    model_version: str | None = None,
    model_digest: str | None = None,
    source: str | None = None,
    framework_name: str = "zambo-local",
    framework_version: str = "",
    anchor_state: str = "off",
    extra_context: dict | None = None,
    extra_not_checked: list | None = None,
) -> dict:
    """Assemble a complete AER-1 receipt record for one local model call."""
    receipt_id = new_receipt_id()
    created_at = now_ts()

    payload = {
        "inputs": request_payload,
        "issuer_claims": {"provenance_class": PROVENANCE_CLASS},
        "outputs": outputs,
        "receipt_schema_version": RECEIPT_SCHEMA_VERSION,
        "tool": tool_name,
    }
    if model_digest:
        payload["model_digest"] = model_digest

    payload_bytes = canonical_json(payload)
    output_hash = sha256_tag(payload_bytes)

    tool = {"name": tool_name, "scope": TOOL_SCOPE, "version": tool_version}

    execution_context: dict = {}
    if model_name is not None:
        model_obj: dict = {"name": model_name}
        if model_version:
            model_obj["version"] = model_version
        if model_digest:
            model_obj["digest"] = model_digest
        execution_context["model"] = model_obj
    if source:
        execution_context["source"] = source
    execution_context["framework"] = {
        "name": framework_name,
        "version": framework_version,
    }
    if extra_context:
        for key, value in extra_context.items():
            execution_context[key] = value

    receipt = {
        "id": receipt_id,
        "receipt_schema_version": RECEIPT_SCHEMA_VERSION,
        "created_at": created_at,
        "tool": tool,
        "provenance_class": PROVENANCE_CLASS,
        "canonical_bytes": canonical_b64(payload_bytes),
        "output_hash": output_hash,
        "input_hash": sha256_tag(request_body),
        "verification_status": "verified",
        "steps": [
            {
                "tool": tool_name,
                "status": step_status,
                "started_at": started_at,
                "completed_at": completed_at,
            }
        ],
        "execution_context": execution_context,
        "negative_record": default_negative_record(
            model_digest_known=bool(model_digest),
            anchor_state=anchor_state,
            extra_not_checked=extra_not_checked,
        ),
    }
    receipt["metadata_hash"] = compute_metadata_hash(receipt)
    return receipt
