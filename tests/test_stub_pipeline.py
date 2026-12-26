"""End-to-end pipeline tests against the faithful Ollama stub.

These tests exercise the real wrapper code path (HTTP client, digest
fetch, receipt build, store append, offline verify) against a stub
server. The inference is stubbed; the pipeline is real.
"""

import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from stub_ollama import STUB_DIGEST_HEX, STUB_MODEL, serve_in_thread  # noqa: E402

from zambo_local.ollama_client import OllamaError, ReceiptedOllama  # noqa: E402
from zambo_local.store import ReceiptStore  # noqa: E402
from zambo_local.verify import verify_receipt  # noqa: E402


class StubPipelineTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server, cls.base_url = serve_in_thread()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = ReceiptStore(os.path.join(self.tmp.name, "receipts.jsonl"))
        self.client = ReceiptedOllama(base_url=self.base_url, store=self.store)

    def tearDown(self):
        self.tmp.cleanup()

    def test_chat_roundtrip(self):
        response, receipt = self.client.chat(
            STUB_MODEL, [{"role": "user", "content": "hello stub"}]
        )
        self.assertIn("stub answer", response["message"]["content"])
        self.assertEqual(
            receipt["execution_context"]["model"]["digest"],
            "sha256:" + STUB_DIGEST_HEX,
        )
        result = verify_receipt(receipt)
        self.assertTrue(result.passed, msg=[(c.name, c.detail) for c in result.checks])
        stored = self.store.get(receipt["id"])
        self.assertIsNotNone(stored)
        self.assertTrue(verify_receipt(stored).passed)

    def test_generate_roundtrip(self):
        response, receipt = self.client.generate(STUB_MODEL, "complete this")
        self.assertIn("stub completion", response["response"])
        self.assertTrue(verify_receipt(receipt).passed)

    def test_unknown_model_is_receipted_rejection(self):
        with self.assertRaises(OllamaError):
            self.client.chat("no-such-model", [{"role": "user", "content": "hi"}])
        records = self.store.all()
        self.assertEqual(len(records), 1)
        self.assertEqual(records[0]["steps"][0]["status"], "error")
        self.assertTrue(verify_receipt(records[0]).passed)


if __name__ == "__main__":
    unittest.main()
