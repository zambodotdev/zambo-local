"""Tool-calling pipeline tests against the faithful Ollama stub.

The stub answers a tools-carrying chat request with a deterministic
tool_calls message, and answers a follow-up carrying a tool result
with a final text answer. Both model calls must be receipted, and the
first receipt's committed output must be the tool_calls message
itself, not an empty string.
"""

import base64
import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from stub_ollama import STUB_MODEL, serve_in_thread  # noqa: E402

from zambo_local.ollama_client import ReceiptedOllama  # noqa: E402
from zambo_local.store import ReceiptStore  # noqa: E402
from zambo_local.verify import verify_receipt  # noqa: E402

TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "get_weather",
            "description": "Get the weather for a place",
            "parameters": {
                "type": "object",
                "properties": {"query": {"type": "string"}},
                "required": ["query"],
            },
        },
    }
]


class ToolsPipelineTests(unittest.TestCase):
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

    def test_tool_call_roundtrip(self):
        messages = [{"role": "user", "content": "weather in Tampa?"}]
        response, receipt = self.client.chat(STUB_MODEL, messages, tools=TOOLS)
        tool_calls = response["message"]["tool_calls"]
        self.assertEqual(tool_calls[0]["function"]["name"], "get_weather")
        payload = json.loads(base64.b64decode(receipt["canonical_bytes"]))
        # The tool definitions are inside the input commitment...
        self.assertEqual(payload["inputs"]["tools"], TOOLS)
        # ...and the committed output is the tool_calls message itself.
        self.assertEqual(payload["outputs"]["tool_calls"], tool_calls)
        self.assertTrue(verify_receipt(receipt).passed)

        messages.append(response["message"])
        messages.append({"role": "tool", "content": "sunny, 27C"})
        response2, receipt2 = self.client.chat(STUB_MODEL, messages, tools=TOOLS)
        self.assertIn("tool result", response2["message"]["content"])
        self.assertTrue(verify_receipt(receipt2).passed)
        self.assertEqual(len(self.store.all()), 2)


if __name__ == "__main__":
    unittest.main()
