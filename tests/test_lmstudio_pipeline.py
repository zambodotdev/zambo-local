"""End-to-end pipeline tests against the faithful LM Studio stub.

These tests exercise the real wrapper code path (HTTP client, model
list fetch, receipt build, store append, offline verify) against a
stub server speaking LM Studio's OpenAI-compatible shapes. The
inference is stubbed; the pipeline is real.
"""

import base64
import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from stub_lmstudio import STUB_MODEL_ID, serve_in_thread  # noqa: E402

from zambo_local.lmstudio_client import ReceiptedLMStudio  # noqa: E402
from zambo_local.ollama_client import OllamaError  # noqa: E402
from zambo_local.store import ReceiptStore  # noqa: E402
from zambo_local.verify import verify_receipt  # noqa: E402


class LMStudioPipelineTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server, cls.base_url = serve_in_thread()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = ReceiptStore(os.path.join(self.tmp.name, "receipts.jsonl"))
        self.client = ReceiptedLMStudio(base_url=self.base_url, store=self.store)

    def tearDown(self):
        self.tmp.cleanup()

    def test_chat_roundtrip(self):
        response, receipt = self.client.chat(
            STUB_MODEL_ID, [{"role": "user", "content": "hello stub"}]
        )
        self.assertIn(
            "stub answer", response["choices"][0]["message"]["content"]
        )
        self.assertEqual(receipt["tool"]["name"], "lmstudio_chat")
        # The identifier is recorded exactly as the server reported it.
        self.assertEqual(
            receipt["execution_context"]["model_reported_id"], STUB_MODEL_ID
        )
        self.assertEqual(
            receipt["execution_context"]["model"]["name"], STUB_MODEL_ID
        )
        # No digest is bound: LM Studio reports none.
        self.assertNotIn(
            "digest", receipt["execution_context"]["model"]
        )
        payload = json.loads(base64.b64decode(receipt["canonical_bytes"]))
        self.assertNotIn("model_digest", payload)
        # The negative record states the server-reported identity plainly.
        not_checked = " ".join(receipt["negative_record"]["not_checked"])
        self.assertIn("LM Studio server reported", not_checked)
        self.assertIn("no digest is bound", not_checked)
        result = verify_receipt(receipt)
        self.assertTrue(
            result.passed, msg=[(c.name, c.detail) for c in result.checks]
        )
        stored = self.store.get(receipt["id"])
        self.assertIsNotNone(stored)
        self.assertTrue(verify_receipt(stored).passed)

    def test_unknown_model_is_receipted_rejection(self):
        with self.assertRaises(OllamaError):
            self.client.chat(
                "no-such-model", [{"role": "user", "content": "hi"}]
            )
        records = self.store.all()
        self.assertEqual(len(records), 1)
        self.assertEqual(records[0]["tool"]["name"], "lmstudio_chat")
        self.assertEqual(records[0]["steps"][0]["status"], "error")
        self.assertTrue(verify_receipt(records[0]).passed)

    def test_tampered_output_fails(self):
        _, receipt = self.client.chat(
            STUB_MODEL_ID, [{"role": "user", "content": "hello stub"}]
        )
        payload = json.loads(base64.b64decode(receipt["canonical_bytes"]))
        payload["outputs"] = payload["outputs"] + " edited"
        from zambo_local.canonical import canonical_b64, canonical_json

        receipt["canonical_bytes"] = canonical_b64(canonical_json(payload))
        result = verify_receipt(receipt)
        self.assertFalse(result.passed)
        self.assertIn(
            "output_commitment", [c.name for c in result.failures()]
        )


if __name__ == "__main__":
    unittest.main()
