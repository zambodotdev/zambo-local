"""Receipt construction and verification, including the tamper tests.

The load-bearing property: if the stored output is changed after the
fact, verification MUST fail. Each tamper test mutates one part of a
valid receipt and asserts the verifier catches it.
"""

import base64
import copy
import json
import unittest

from zambo_local.canonical import canonical_b64, canonical_json
from zambo_local.receipt import build_receipt
from zambo_local.verify import FAIL, PASS, verify_receipt

REQUEST = {
    "model": "qwen2.5:0.5b",
    "messages": [{"role": "user", "content": "say hello"}],
    "stream": False,
}
DIGEST = "sha256:" + "ab" * 32


def make_receipt(outputs="hello"):
    return build_receipt(
        tool_name="ollama_chat",
        tool_version="0.1.0",
        request_payload=REQUEST,
        request_body=canonical_json(REQUEST),
        outputs=outputs,
        started_at="2026-12-26T12:00:00.000Z",
        completed_at="2026-12-26T12:00:01.000Z",
        model_name="qwen2.5:0.5b",
        model_version="494.03M",
        model_digest=DIGEST,
        source="ollama at http://127.0.0.1:11434",
        framework_version="0.1.0",
    )


def check_status(result, name):
    for check in result.checks:
        if check.name == name:
            return check.status
    raise AssertionError(f"no check named {name}")


class RoundTripTests(unittest.TestCase):
    def test_valid_receipt_passes(self):
        result = verify_receipt(make_receipt())
        self.assertTrue(result.passed, msg=[(c.name, c.detail) for c in result.checks])
        self.assertEqual(check_status(result, "output_commitment"), PASS)
        self.assertEqual(check_status(result, "metadata_binding"), PASS)
        self.assertEqual(check_status(result, "input_commitment"), PASS)
        self.assertEqual(check_status(result, "model_digest_binding"), PASS)

    def test_provenance_class_is_local_not_zambo(self):
        receipt = make_receipt()
        self.assertEqual(receipt["provenance_class"], "EXECUTED BY ZAMBO-LOCAL")


class TamperTests(unittest.TestCase):
    def test_tampered_output_fails(self):
        # Rewrite the committed payload with a different output, keeping
        # the original output_hash: the commitment must not match.
        receipt = make_receipt(outputs="hello")
        payload = json.loads(base64.b64decode(receipt["canonical_bytes"]).decode())
        payload["outputs"] = "hello, and also I did your taxes"
        receipt["canonical_bytes"] = canonical_b64(canonical_json(payload))
        result = verify_receipt(receipt)
        self.assertFalse(result.passed)
        self.assertEqual(check_status(result, "output_commitment"), FAIL)

    def test_tampered_output_and_rehashed_hash_fails_metadata(self):
        # A smarter tamper: change the output AND the output_hash to
        # match. The metadata block still binds the original output_hash,
        # so the metadata binding must fail.
        receipt = make_receipt(outputs="hello")
        payload = json.loads(base64.b64decode(receipt["canonical_bytes"]).decode())
        payload["outputs"] = "forged"
        new_bytes = canonical_json(payload)
        receipt["canonical_bytes"] = canonical_b64(new_bytes)
        from zambo_local.canonical import sha256_tag

        receipt["output_hash"] = sha256_tag(new_bytes)
        result = verify_receipt(receipt)
        self.assertFalse(result.passed)
        self.assertEqual(check_status(result, "metadata_binding"), FAIL)

    def test_tampered_created_at_fails(self):
        receipt = make_receipt()
        receipt["created_at"] = "2026-12-26T12:05:00.000Z"
        result = verify_receipt(receipt)
        self.assertFalse(result.passed)
        self.assertEqual(check_status(result, "metadata_binding"), FAIL)

    def test_tampered_model_digest_in_context_fails(self):
        receipt = make_receipt()
        receipt["execution_context"]["model"]["digest"] = "sha256:" + "00" * 32
        result = verify_receipt(receipt)
        self.assertFalse(result.passed)
        self.assertEqual(check_status(result, "model_digest_binding"), FAIL)

    def test_tampered_inputs_fail_input_commitment(self):
        receipt = make_receipt()
        payload = json.loads(base64.b64decode(receipt["canonical_bytes"]).decode())
        payload["inputs"]["messages"][0]["content"] = "a different prompt"
        new_bytes = canonical_json(payload)
        receipt["canonical_bytes"] = canonical_b64(new_bytes)
        from zambo_local.canonical import sha256_tag

        receipt["output_hash"] = sha256_tag(new_bytes)
        # Fix the metadata binding too, so only the input commitment can catch it.
        from zambo_local.receipt import compute_metadata_hash

        receipt["metadata_hash"] = compute_metadata_hash(receipt)
        result = verify_receipt(receipt)
        self.assertFalse(result.passed)
        self.assertEqual(check_status(result, "input_commitment"), FAIL)

    def test_noncanonical_base64_fails(self):
        receipt = make_receipt()
        receipt["canonical_bytes"] = receipt["canonical_bytes"].rstrip("=")
        result = verify_receipt(receipt)
        self.assertFalse(result.passed)
        self.assertEqual(check_status(result, "canonical_base64"), FAIL)

    def test_impossible_date_fails(self):
        receipt = make_receipt()
        receipt["created_at"] = "2026-02-30T12:00:00.000Z"
        result = verify_receipt(receipt)
        self.assertFalse(result.passed)
        self.assertEqual(check_status(result, "created_at"), FAIL)

    def test_store_line_tamper_fails(self):
        # The exact scenario the store exists for: someone edits the
        # stored JSONL record's output after the fact.
        receipt = make_receipt(outputs="the real answer")
        stored_line = json.dumps(receipt, ensure_ascii=False)
        tampered = json.loads(stored_line)
        payload = json.loads(base64.b64decode(tampered["canonical_bytes"]).decode())
        payload["outputs"] = "an edited answer"
        tampered["canonical_bytes"] = canonical_b64(canonical_json(payload))
        result = verify_receipt(tampered)
        self.assertFalse(result.passed)


if __name__ == "__main__":
    unittest.main()
