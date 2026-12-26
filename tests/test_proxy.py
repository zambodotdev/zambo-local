"""Receipting proxy tests against the faithful Ollama stub.

The proxy is exercised over real HTTP: requests go client -> proxy ->
stub Ollama, responses come back untouched, and receipts land in the
store for chat and generate calls only.
"""

import base64
import http.client
import json
import os
import sys
import tempfile
import threading
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from stub_ollama import STUB_MODEL, serve_in_thread  # noqa: E402

from zambo_local.proxy import serve_proxy  # noqa: E402
from zambo_local.store import ReceiptStore  # noqa: E402
from zambo_local.verify import verify_receipt  # noqa: E402


def _post(port, path, payload):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=30)
    body = json.dumps(payload).encode("utf-8")
    conn.request("POST", path, body=body, headers={"Content-Type": "application/json"})
    response = conn.getresponse()
    raw = response.read()
    status = response.status
    conn.close()
    return status, raw


def _get(port, path):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=30)
    conn.request("GET", path)
    response = conn.getresponse()
    raw = response.read()
    status = response.status
    conn.close()
    return status, raw


def _payload(receipt):
    return json.loads(base64.b64decode(receipt["canonical_bytes"]))


class ProxyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.upstream, cls.upstream_url = serve_in_thread()

    @classmethod
    def tearDownClass(cls):
        cls.upstream.shutdown()

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = ReceiptStore(os.path.join(self.tmp.name, "receipts.jsonl"))
        self.server = serve_proxy(
            port=0, upstream=self.upstream_url, store=self.store
        )
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.tmp.cleanup()

    def test_nonstreaming_chat_receipted(self):
        status, raw = _post(
            self.port,
            "/api/chat",
            {
                "model": STUB_MODEL,
                "messages": [{"role": "user", "content": "hello proxy"}],
                "stream": False,
            },
        )
        self.assertEqual(status, 200)
        response = json.loads(raw)
        self.assertIn("stub answer", response["message"]["content"])
        records = self.store.all()
        self.assertEqual(len(records), 1)
        receipt = records[0]
        self.assertEqual(receipt["tool"]["name"], "ollama_chat")
        self.assertIn("via the zambo-local proxy", receipt["execution_context"]["source"])
        payload = _payload(receipt)
        self.assertEqual(
            payload["outputs"],
            "stub answer: I received your message about 'hello proxy'.",
        )
        self.assertTrue(verify_receipt(receipt).passed)

    def test_streaming_chat_receipted_with_assembled_output(self):
        status, raw = _post(
            self.port,
            "/api/chat",
            {
                "model": STUB_MODEL,
                "messages": [{"role": "user", "content": "stream please"}],
                "stream": True,
            },
        )
        self.assertEqual(status, 200)
        lines = [line for line in raw.decode("utf-8").splitlines() if line.strip()]
        self.assertGreaterEqual(len(lines), 3)
        assembled = "".join(
            (json.loads(line).get("message") or {}).get("content", "")
            for line in lines
        )
        self.assertEqual(
            assembled,
            "stub answer: I received your message about 'stream please'.",
        )
        records = self.store.all()
        self.assertEqual(len(records), 1)
        payload = _payload(records[0])
        # The receipt commits to the assembled content, and the recorded
        # request keeps the client's stream: true.
        self.assertEqual(payload["outputs"], assembled)
        self.assertTrue(payload["inputs"]["stream"])
        self.assertTrue(verify_receipt(records[0]).passed)

    def test_openai_chat_receipted(self):
        status, raw = _post(
            self.port,
            "/v1/chat/completions",
            {
                "model": STUB_MODEL,
                "messages": [{"role": "user", "content": "hello openai shape"}],
            },
        )
        self.assertEqual(status, 200)
        response = json.loads(raw)
        self.assertIn(
            "stub answer", response["choices"][0]["message"]["content"]
        )
        records = self.store.all()
        self.assertEqual(len(records), 1)
        receipt = records[0]
        self.assertEqual(receipt["tool"]["name"], "openai_chat")
        # The Ollama-reported digest binds on this route too.
        self.assertIn(
            "digest", receipt["execution_context"]["model"]
        )
        payload = _payload(receipt)
        self.assertEqual(
            payload["outputs"],
            "stub answer: I received your message about 'hello openai shape'.",
        )
        self.assertTrue(verify_receipt(receipt).passed)

    def test_openai_streaming_chat_receipted(self):
        status, raw = _post(
            self.port,
            "/v1/chat/completions",
            {
                "model": STUB_MODEL,
                "messages": [{"role": "user", "content": "stream openai"}],
                "stream": True,
            },
        )
        self.assertEqual(status, 200)
        text = raw.decode("utf-8")
        self.assertIn("data: [DONE]", text)
        assembled = ""
        for line in text.splitlines():
            if line.startswith("data: ") and line != "data: [DONE]":
                chunk = json.loads(line[len("data: "):])
                delta = chunk["choices"][0].get("delta") or {}
                assembled += delta.get("content") or ""
        self.assertEqual(
            assembled,
            "stub answer: I received your message about 'stream openai'.",
        )
        records = self.store.all()
        self.assertEqual(len(records), 1)
        payload = _payload(records[0])
        self.assertEqual(payload["outputs"], assembled)
        self.assertTrue(payload["inputs"]["stream"])
        self.assertTrue(verify_receipt(records[0]).passed)

    def test_passthrough_paths_are_not_receipted(self):
        status, raw = _get(self.port, "/api/tags")
        self.assertEqual(status, 200)
        self.assertIn(STUB_MODEL, raw.decode("utf-8"))
        self.assertEqual(self.store.all(), [])

    def test_rejection_is_receipted(self):
        status, _ = _post(
            self.port,
            "/api/chat",
            {
                "model": "no-such-model",
                "messages": [{"role": "user", "content": "hi"}],
                "stream": False,
            },
        )
        self.assertEqual(status, 404)
        records = self.store.all()
        self.assertEqual(len(records), 1)
        self.assertEqual(records[0]["steps"][0]["status"], "error")
        self.assertTrue(verify_receipt(records[0]).passed)


if __name__ == "__main__":
    unittest.main()
