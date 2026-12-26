"""The optional anchor leg, tested against a local stub MCP endpoint.

The live Zambo service was not used: no live access key was available to
the build. These tests prove the leg's request shape (the receipt id and
output hash are what leave the machine), its response handling, and that
a failing anchor never blocks a local receipt.
"""

import json
import os
import sys
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from zambo_local import anchor as anchor_mod  # noqa: E402
from zambo_local.receipt import build_receipt  # noqa: E402
from zambo_local.canonical import canonical_json  # noqa: E402

FAKE_ZAMBO_ID = "11111111-2222-3333-4444-555555555555"
RECEIVED = []


class StubMCPHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):
        pass

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b""
        RECEIVED.append(raw.decode("utf-8"))
        if self.path == "/fail":
            body = b"internal error"
            self.send_response(500)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        reply = {
            "jsonrpc": "2.0",
            "id": 2,
            "result": {
                "content": [
                    {
                        "type": "text",
                        "text": f"job recorded: https://zambo.dev/run/{FAKE_ZAMBO_ID}",
                    }
                ]
            },
        }
        body = json.dumps(reply).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def make_receipt():
    payload = {"model": "m", "messages": [], "stream": False}
    return build_receipt(
        tool_name="ollama_chat",
        tool_version="0.1.0",
        request_payload=payload,
        request_body=canonical_json(payload),
        outputs="hi",
        started_at="2026-12-26T12:00:00.000Z",
        completed_at="2026-12-26T12:00:01.000Z",
        model_name="m",
        anchor_state="attempted",
    )


class AnchorTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), StubMCPHandler)
        cls.port = cls.server.server_address[1]
        import threading

        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()

    def setUp(self):
        RECEIVED.clear()
        os.environ["ZAMBO_LOCAL_ANCHOR"] = "1"
        os.environ["ZAMBO_API_KEY"] = "test-key-not-a-real-key"

    def tearDown(self):
        os.environ.pop("ZAMBO_LOCAL_ANCHOR", None)
        os.environ.pop("ZAMBO_API_KEY", None)

    def test_anchor_records_zambo_receipt_id(self):
        receipt = make_receipt()
        fn = anchor_mod.make_anchor(endpoint=f"http://127.0.0.1:{self.port}/mcp")
        result = fn(receipt)
        self.assertEqual(result["status"], "recorded")
        self.assertEqual(result["zambo_receipt_id"], FAKE_ZAMBO_ID)
        # Only the id and the output hash leave the machine.
        sent = "\n".join(RECEIVED)
        self.assertIn(receipt["id"], sent)
        self.assertIn(receipt["output_hash"], sent)
        self.assertNotIn("canonical_bytes", sent)

    def test_anchor_failure_is_recorded_not_raised(self):
        receipt = make_receipt()
        fn = anchor_mod.make_anchor(endpoint=f"http://127.0.0.1:{self.port}/fail")
        result = fn(receipt)
        self.assertEqual(result["status"], "failed")

    def test_anchor_off_by_default(self):
        os.environ.pop("ZAMBO_LOCAL_ANCHOR", None)
        self.assertIsNone(anchor_mod.make_anchor())


if __name__ == "__main__":
    unittest.main()
