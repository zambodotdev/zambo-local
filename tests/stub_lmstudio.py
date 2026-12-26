"""A faithful local stub of the LM Studio server's OpenAI-compatible API.

It implements exactly the endpoints zambo-local uses (GET /v1/models,
POST /v1/chat/completions) with the same response shapes as a real LM
Studio server, and answers deterministically. It is NOT a model and
NOT LM Studio: the text it returns is a fixed template built from the
prompt. Receipts produced against this stub are pipeline tests, not
model inference.
"""

from __future__ import annotations

import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

STUB_MODEL_ID = "stub-chat-0.1b"


def _model_entry():
    return {"id": STUB_MODEL_ID, "object": "model", "owned_by": "stub"}


class StubLMStudioHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):  # keep test output clean
        pass

    def _send_json(self, obj, status=200):
        body = json.dumps(obj).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _read_json(self):
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b"{}"
        return json.loads(raw.decode("utf-8"))

    def do_GET(self):
        if self.path == "/v1/models":
            self._send_json({"object": "list", "data": [_model_entry()]})
        else:
            self._send_json({"error": {"message": "not found"}}, status=404)

    def do_POST(self):
        payload = self._read_json()
        if self.path == "/v1/chat/completions":
            if payload.get("model") != STUB_MODEL_ID:
                self._send_json(
                    {
                        "error": {
                            "message": f"model '{payload.get('model')}' not found",
                            "type": "invalid_request_error",
                        }
                    },
                    status=404,
                )
                return
            last = ""
            for message in payload.get("messages", []):
                if message.get("role") == "user":
                    last = message.get("content", "")
            self._send_json(
                {
                    "id": "chatcmpl-stub",
                    "object": "chat.completion",
                    "created": 1766836800,
                    "model": STUB_MODEL_ID,
                    "choices": [
                        {
                            "index": 0,
                            "message": {
                                "role": "assistant",
                                "content": f"stub answer: I received your message about '{last}'.",
                            },
                            "finish_reason": "stop",
                        }
                    ],
                    "usage": {
                        "prompt_tokens": 5,
                        "completion_tokens": 9,
                        "total_tokens": 14,
                    },
                }
            )
        else:
            self._send_json({"error": {"message": "not found"}}, status=404)


def serve_in_thread():
    """Start the stub on an ephemeral localhost port. Returns (server, url)."""
    server = ThreadingHTTPServer(("127.0.0.1", 0), StubLMStudioHandler)
    port = server.server_address[1]
    import threading

    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, f"http://127.0.0.1:{port}"
