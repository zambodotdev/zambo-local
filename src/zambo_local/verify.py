"""Offline verification of AER-1 receipts, following Section 6.

The verifier runs with no network access. It reads the core fields,
confirms they are present and well formed, decodes the canonical bytes,
recomputes the output commitment, rebuilds the canonical metadata block
and recomputes the metadata binding, and reproduces the input commitment
under the producer's published byte layout. Anchors are reported as
"not checked" when present: an offline check does not evaluate external
anchors, and it never upgrades producer-asserted context into attested
fact.

What a pass means, in the draft's own terms: the saved result was not
changed after the fact. It never means the result was correct.
"""

from __future__ import annotations

import json

from .canonical import canonical_json, decode_b64, is_canonical_b64, sha256_tag
from .receipt import (
    compute_metadata_hash,
    input_hash_for,
    is_valid_receipt_id,
    parse_ts_strict,
)

PASS = "pass"
FAIL = "fail"
NOT_CHECKED = "not_checked"

CORE_MEMBERS = (
    "id",
    "receipt_schema_version",
    "created_at",
    "tool",
    "provenance_class",
    "canonical_bytes",
    "output_hash",
    "verification_status",
)


class Check:
    def __init__(self, name: str, status: str, detail: str):
        self.name = name
        self.status = status
        self.detail = detail

    def __repr__(self):
        return f"Check({self.name!r}, {self.status!r}, {self.detail!r})"


class VerifyResult:
    def __init__(self, receipt_id, checks):
        self.receipt_id = receipt_id
        self.checks = checks

    @property
    def passed(self) -> bool:
        return all(c.status != FAIL for c in self.checks)

    def failures(self):
        return [c for c in self.checks if c.status == FAIL]


def verify_receipt(receipt) -> VerifyResult:
    checks: list[Check] = []
    receipt_id = receipt.get("id") if isinstance(receipt, dict) else None

    if not isinstance(receipt, dict):
        checks.append(Check("structure", FAIL, "the record is not a JSON object"))
        return VerifyResult(receipt_id, checks)

    # 1. Required core members present.
    missing = [m for m in CORE_MEMBERS if m not in receipt]
    tool = receipt.get("tool")
    if not isinstance(tool, dict) or any(
        k not in tool for k in ("name", "scope", "version")
    ):
        missing.append("tool{name,scope,version}")
    if missing:
        checks.append(
            Check(
                "structure",
                FAIL,
                "missing or malformed core members: " + ", ".join(missing),
            )
        )
        return VerifyResult(receipt_id, checks)
    checks.append(Check("structure", PASS, "all core members are present and well formed"))

    # 2. Receipt id form.
    if is_valid_receipt_id(receipt["id"]):
        checks.append(Check("id_form", PASS, "id is a lowercase, non-nil UUID"))
    else:
        checks.append(
            Check("id_form", FAIL, "id is not a lowercase, non-nil UUID in canonical spelling")
        )

    # 3. Timestamp is a real RFC 3339 date and time.
    if parse_ts_strict(receipt["created_at"]) is not None:
        checks.append(Check("created_at", PASS, "created_at is a real RFC 3339 date and time"))
    else:
        checks.append(
            Check(
                "created_at",
                FAIL,
                "created_at is not a valid RFC 3339 timestamp (impossible date, leap second, or wrong shape)",
            )
        )

    # 4. canonical_bytes carries the canonical base64 spelling.
    canonical_bytes_value = receipt["canonical_bytes"]
    if not is_canonical_b64(canonical_bytes_value):
        checks.append(
            Check(
                "canonical_base64",
                FAIL,
                "canonical_bytes is not the canonical base64 spelling of its bytes",
            )
        )
        return VerifyResult(receipt_id, checks)
    checks.append(Check("canonical_base64", PASS, "canonical_bytes is the canonical base64 spelling"))
    payload_bytes = decode_b64(canonical_bytes_value)

    # 5. The canonical bytes are strict UTF-8 (Section 4).
    try:
        payload_text = payload_bytes.decode("utf-8", errors="strict")
    except UnicodeDecodeError:
        checks.append(Check("canonical_utf8", FAIL, "canonical bytes are not valid UTF-8"))
        return VerifyResult(receipt_id, checks)
    checks.append(Check("canonical_utf8", PASS, "canonical bytes decode as strict UTF-8"))

    # 6. The output commitment: SHA-256 of the decoded canonical bytes.
    recomputed = sha256_tag(payload_bytes)
    if recomputed == receipt["output_hash"]:
        checks.append(
            Check(
                "output_commitment",
                PASS,
                "SHA-256 of the canonical bytes matches output_hash; the saved result was not changed",
            )
        )
    else:
        checks.append(
            Check(
                "output_commitment",
                FAIL,
                "SHA-256 of the canonical bytes does not match output_hash; the saved result was changed after the fact, or these are not the committed bytes",
            )
        )

    # 7. The payload inside the commitment agrees with the envelope.
    try:
        payload = json.loads(payload_text)
    except json.JSONDecodeError:
        payload = None
    if not isinstance(payload, dict):
        checks.append(Check("payload_form", FAIL, "canonical bytes do not hold a JSON object"))
        return VerifyResult(receipt_id, checks)
    disagreements = []
    if payload.get("receipt_schema_version") != receipt["receipt_schema_version"]:
        disagreements.append("receipt_schema_version")
    if payload.get("tool") != tool["name"]:
        disagreements.append("tool")
    issuer_claims = payload.get("issuer_claims")
    if not isinstance(issuer_claims, dict) or (
        issuer_claims.get("provenance_class") != receipt["provenance_class"]
    ):
        disagreements.append("provenance_class")
    if disagreements:
        checks.append(
            Check(
                "payload_consistency",
                FAIL,
                "committed payload disagrees with the envelope on: " + ", ".join(disagreements),
            )
        )
    else:
        checks.append(
            Check("payload_consistency", PASS, "committed payload agrees with the envelope members")
        )

    # 8. The metadata binding (Section 3.1), required at schema 0.4.
    if "metadata_hash" in receipt:
        if compute_metadata_hash(receipt) == receipt["metadata_hash"]:
            checks.append(
                Check(
                    "metadata_binding",
                    PASS,
                    "metadata_hash recomputes over the canonical metadata block; id, timestamp, tool, and output_hash are bound as recorded",
                )
            )
        else:
            checks.append(
                Check(
                    "metadata_binding",
                    FAIL,
                    "metadata_hash does not recompute over the canonical metadata block; a bound member was changed after issuance",
                )
            )
    elif receipt["receipt_schema_version"] >= "0.4":
        checks.append(
            Check("metadata_binding", FAIL, "metadata_hash is required at receipt_schema_version 0.4 and is absent")
        )
    else:
        checks.append(Check("metadata_binding", NOT_CHECKED, "no metadata_hash member to recompute"))

    # 9. The input commitment (Section 3.3) under the published byte layout.
    if "input_hash" in receipt:
        if input_hash_for(payload.get("inputs")) == receipt["input_hash"]:
            checks.append(
                Check(
                    "input_commitment",
                    PASS,
                    "input_hash reproduces from the committed inputs under the published byte layout",
                )
            )
        else:
            checks.append(
                Check(
                    "input_commitment",
                    FAIL,
                    "input_hash does not reproduce from the committed inputs under the published byte layout",
                )
            )
    else:
        checks.append(Check("input_commitment", NOT_CHECKED, "no input_hash member to reproduce"))

    # 10. The model digest binding: committed payload against asserted context.
    committed_digest = payload.get("model_digest")
    context = receipt.get("execution_context")
    context_digest = None
    if isinstance(context, dict) and isinstance(context.get("model"), dict):
        context_digest = context["model"].get("digest")
    if committed_digest is not None:
        if context_digest == committed_digest:
            checks.append(
                Check(
                    "model_digest_binding",
                    PASS,
                    "the model digest inside the output commitment matches the execution context",
                )
            )
        else:
            checks.append(
                Check(
                    "model_digest_binding",
                    FAIL,
                    "the model digest inside the output commitment does not match the execution context",
                )
            )
    else:
        checks.append(
            Check(
                "model_digest_binding",
                NOT_CHECKED,
                "no model digest is committed in this receipt (see the negative record)",
            )
        )

    # 11. Anchors are reported, never silently upgraded (Section 6).
    if "anchor" in receipt:
        checks.append(
            Check(
                "anchor",
                NOT_CHECKED,
                "an anchor member is present; the offline verifier does not evaluate external anchors",
            )
        )

    return VerifyResult(receipt_id, checks)


def format_report(receipt, result: VerifyResult) -> str:
    lines = []
    lines.append(f"receipt {result.receipt_id}")
    if isinstance(receipt, dict):
        tool = receipt.get("tool") or {}
        lines.append(
            f"tool {tool.get('name')} {tool.get('version')} scope {tool.get('scope')}"
        )
        lines.append(f"provenance_class {receipt.get('provenance_class')}")
        lines.append(f"created_at {receipt.get('created_at')}")
    if result.passed:
        lines.append(
            "verdict: PASS, the record is internally consistent and the saved "
            "result matches its commitment"
        )
    else:
        lines.append("verdict: FAIL")
        for failure in result.failures():
            lines.append(f"  failed: {failure.name}: {failure.detail}")
    lines.append("checks:")
    for check in result.checks:
        lines.append(f"  [{check.status}] {check.name}: {check.detail}")
    context = receipt.get("execution_context") if isinstance(receipt, dict) else None
    if isinstance(context, dict) and context:
        lines.append(
            "execution_context (producer-asserted, surfaced as recorded, never "
            f"upgraded): {json.dumps(context, ensure_ascii=False)}"
        )
    negative = receipt.get("negative_record") if isinstance(receipt, dict) else None
    if isinstance(negative, dict) and negative:
        lines.append(
            f"negative_record (producer-asserted): {json.dumps(negative, ensure_ascii=False)}"
        )
    lines.append(
        "note: verification proves the saved result was not changed after the "
        "fact. It never proves the result was correct."
    )
    return "\n".join(lines)
