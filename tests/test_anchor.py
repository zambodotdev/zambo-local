"""The optional anchor leg, tested against a local stub MCP endpoint.

The stub speaks the live endpoint's protocol, verified first-hand
against production: one JSON-RPC request per HTTP exchange, a session
id issued by the initialize exchange, and the tools/call carrying the
local_receipt_hash argument the live tool schema defines.

The keyed live round trip was not run: no active Zambo key was
available to the build. These tests prove the leg's wire shape (the
digest rides as the local_receipt_hash field; the prompt, the output,
and the receipt body never leave the machine), its response handling,
and that a failing anchor never blocks a local receipt.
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
DISTINCTIVE_OUTPUT = "stub-output-7f3a-do-not-send"
EXCHANGES = []  # one parsed JSON object per HTTP exchange, in order


class StubMCPHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):
        pass

    def _reply(self, obj, status=200, session=None):
        body = json.dumps(obj).encode("utf-8") if obj is not None else b""
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        if session:
            self.send_header("Mcp-Session-Id", session)
        self.end_headers()
        if body:
            self.wfile.write(body)

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b""
        message = json.loads(raw.decode("utf-8"))
        EXCHANGES.append(message)
        method = message.get("method")
        if method == "initialize":
            self._reply(
                {
                    "jsonrpc": "2.0",
                    "id": message.get("id"),
                    "result": {"protocolVersion": "2025-03-26"},
                },
                session="stub-session-1",
            )
        elif method == "notifications/initialized":
            self._reply(None, status=202)
        elif method == "tools/call":
            if self.path == "/fail":
                body = b"internal error"
                self.send_response(500)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            self._reply(
                {
                    "jsonrpc": "2.0",
                    "id": message.get("id"),
                    "result": {
                        "content": [
                            {
                                "type": "text",
                                "text": f"job recorded: https://zambo.dev/run/{FAKE_ZAMBO_ID}",
                            }
                        ]
                    },
                }
            )
        else:
            self._reply({"error": "unknown method"}, status=400)


def make_receipt():
    payload = {"model": "m", "messages": [], "stream": False}
    return build_receipt(
        tool_name="ollama_chat",
        tool_version="0.1.1",
        request_payload=payload,
        request_body=canonical_json(payload),
        outputs=DISTINCTIVE_OUTPUT,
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
        EXCHANGES.clear()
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
        self.assertEqual(result["local_receipt_hash"], receipt["output_hash"])

    def test_wire_shape_matches_the_live_contract(self):
        receipt = make_receipt()
        fn = anchor_mod.make_anchor(endpoint=f"http://127.0.0.1:{self.port}/mcp")
        fn(receipt)
        # One JSON-RPC request per HTTP exchange, initialize first.
        methods = [m.get("method") for m in EXCHANGES]
        self.assertEqual(
            methods, ["initialize", "notifications/initialized", "tools/call"]
        )
        call = EXCHANGES[-1]
        self.assertEqual(call["params"]["name"], "zambo_universal")
        arguments = call["params"]["arguments"]
        # The digest rides as the field the live schema defines.
        self.assertEqual(arguments["local_receipt_hash"], receipt["output_hash"])
        self.assertIn(receipt["id"], arguments["need"])
        # Nothing else about the local job leaves the machine.
        sent = json.dumps(EXCHANGES)
        self.assertNotIn("canonical_bytes", sent)
        self.assertNotIn(DISTINCTIVE_OUTPUT, sent)
        self.assertNotIn("output_hash", sent.replace("local_receipt_hash", ""))

    def test_anchor_failure_is_recorded_not_raised(self):
        receipt = make_receipt()
        fn = anchor_mod.make_anchor(endpoint=f"http://127.0.0.1:{self.port}/fail")
        result = fn(receipt)
        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["local_receipt_hash"], receipt["output_hash"])

    def test_anchor_off_by_default(self):
        os.environ.pop("ZAMBO_LOCAL_ANCHOR", None)
        self.assertIsNone(anchor_mod.make_anchor())


if __name__ == "__main__":
    unittest.main()
