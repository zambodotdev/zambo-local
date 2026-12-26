"""A faithful local stub of the Ollama HTTP API, for tests and demos.

It implements exactly the endpoints zambo-local uses (/api/tags,
/api/show, /api/chat, /api/generate) with the same response shapes as a
real Ollama server, and answers deterministically. It is NOT a model: the
text it returns is a fixed template built from the prompt, and every
receipt it produces says the framework is zambo-local talking to a stub
only in the sense that the endpoint is local. Anyone reading a receipt
produced against this stub should treat the run as a pipeline test, not
as model inference. The demo material in examples/ states plainly which
kind of run produced it.
"""

from __future__ import annotations

import hashlib
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

STUB_MODEL = "stub-echo:0.1b"
STUB_DIGEST_HEX = hashlib.sha256(b"zambo-local stub model weights").hexdigest()


def _model_entry():
    return {
        "name": STUB_MODEL,
        "model": STUB_MODEL,
        "modified_at": "2026-12-26T00:00:00Z",
        "size": 123456,
        "digest": STUB_DIGEST_HEX,
        "details": {
            "format": "gguf",
            "family": "stub",
            "families": ["stub"],
            "parameter_size": "0.1B",
            "quantization_level": "Q4_K_M",
        },
    }


class StubOllamaHandler(BaseHTTPRequestHandler):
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
        if self.path == "/api/tags":
            self._send_json({"models": [_model_entry()]})
        else:
            self._send_json({"error": "not found"}, status=404)

    def _send_sse(self, objects, status=200):
        parts = []
        for obj in objects:
            parts.append("data: " + json.dumps(obj) + "\n\n")
        parts.append("data: [DONE]\n\n")
        body = "".join(parts).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _send_ndjson(self, objects, status=200):
        body = b"".join(
            (json.dumps(obj) + "\n").encode("utf-8") for obj in objects
        )
        self.send_response(status)
        self.send_header("Content-Type", "application/x-ndjson")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        payload = self._read_json()
        if self.path == "/api/show":
            self._send_json(
                {
                    "modelfile": "# stub modelfile",
                    "parameters": "temperature 0",
                    "template": "{{ .Prompt }}",
                    "details": _model_entry()["details"],
                }
            )
        elif self.path == "/api/chat":
            if payload.get("model") != STUB_MODEL:
                self._send_json(
                    {"error": f"model '{payload.get('model')}' not found"}, status=404
                )
                return
            messages = payload.get("messages", [])
            last = ""
            for message in messages:
                if message.get("role") == "user":
                    last = message.get("content", "")
            if any(m.get("role") == "tool" for m in messages):
                message = {
                    "role": "assistant",
                    "content": "stub final answer, using the tool result.",
                }
            elif payload.get("tools"):
                tool = payload["tools"][0]
                name = (tool.get("function") or {}).get("name", "stub_tool")
                message = {
                    "role": "assistant",
                    "content": "",
                    "tool_calls": [
                        {
                            "function": {
                                "name": name,
                                "arguments": {"query": last},
                            }
                        }
                    ],
                }
            else:
                message = {
                    "role": "assistant",
                    "content": f"stub answer: I received your message about '{last}'.",
                }
            if payload.get("stream"):
                content = message.get("content", "")
                chunks = [
                    {
                        "model": STUB_MODEL,
                        "created_at": "2026-12-26T00:00:01Z",
                        "message": {"role": "assistant", "content": content[:5]},
                        "done": False,
                    },
                    {
                        "model": STUB_MODEL,
                        "created_at": "2026-12-26T00:00:01Z",
                        "message": {"role": "assistant", "content": content[5:]},
                        "done": False,
                    },
                    {
                        "model": STUB_MODEL,
                        "created_at": "2026-12-26T00:00:01Z",
                        "message": {"role": "assistant", "content": ""},
                        "done": True,
                        "done_reason": "stop",
                    },
                ]
                if message.get("tool_calls"):
                    chunks[0]["message"] = {
                        "role": "assistant",
                        "content": "",
                        "tool_calls": message["tool_calls"],
                    }
                    chunks[1]["message"] = {"role": "assistant", "content": ""}
                self._send_ndjson(chunks)
                return
            self._send_json(
                {
                    "model": STUB_MODEL,
                    "created_at": "2026-12-26T00:00:01Z",
                    "message": message,
                    "done": True,
                    "done_reason": "stop",
                }
            )
        elif self.path == "/api/generate":
            if payload.get("model") != STUB_MODEL:
                self._send_json(
                    {"error": f"model '{payload.get('model')}' not found"}, status=404
                )
                return
            prompt = payload.get("prompt", "")
            text = f"stub completion for: {prompt}"
            if payload.get("stream"):
                self._send_ndjson(
                    [
                        {
                            "model": STUB_MODEL,
                            "created_at": "2026-12-26T00:00:01Z",
                            "response": text[:6],
                            "done": False,
                        },
                        {
                            "model": STUB_MODEL,
                            "created_at": "2026-12-26T00:00:01Z",
                            "response": text[6:],
                            "done": False,
                        },
                        {
                            "model": STUB_MODEL,
                            "created_at": "2026-12-26T00:00:01Z",
                            "response": "",
                            "done": True,
                            "done_reason": "stop",
                        },
                    ]
                )
                return
            self._send_json(
                {
                    "model": STUB_MODEL,
                    "created_at": "2026-12-26T00:00:01Z",
                    "response": text,
                    "done": True,
                    "done_reason": "stop",
                }
            )
        elif self.path == "/v1/chat/completions":
            # Ollama also serves an OpenAI-compatible API; same stub
            # answers, OpenAI shapes.
            if payload.get("model") != STUB_MODEL:
                self._send_json(
                    {"error": {"message": f"model '{payload.get('model')}' not found"}},
                    status=404,
                )
                return
            last = ""
            for message in payload.get("messages", []):
                if message.get("role") == "user":
                    last = message.get("content", "")
            content = f"stub answer: I received your message about '{last}'."
            if payload.get("stream"):
                self._send_sse(
                    [
                        {
                            "id": "chatcmpl-stub",
                            "object": "chat.completion.chunk",
                            "model": STUB_MODEL,
                            "choices": [
                                {
                                    "index": 0,
                                    "delta": {"role": "assistant", "content": content[:5]},
                                    "finish_reason": None,
                                }
                            ],
                        },
                        {
                            "id": "chatcmpl-stub",
                            "object": "chat.completion.chunk",
                            "model": STUB_MODEL,
                            "choices": [
                                {
                                    "index": 0,
                                    "delta": {"content": content[5:]},
                                    "finish_reason": None,
                                }
                            ],
                        },
                        {
                            "id": "chatcmpl-stub",
                            "object": "chat.completion.chunk",
                            "model": STUB_MODEL,
                            "choices": [
                                {
                                    "index": 0,
                                    "delta": {},
                                    "finish_reason": "stop",
                                }
                            ],
                        },
                    ]
                )
                return
            self._send_json(
                {
                    "id": "chatcmpl-stub",
                    "object": "chat.completion",
                    "model": STUB_MODEL,
                    "choices": [
                        {
                            "index": 0,
                            "message": {"role": "assistant", "content": content},
                            "finish_reason": "stop",
                        }
                    ],
                }
            )
        else:
            self._send_json({"error": "not found"}, status=404)


def serve_in_thread():
    """Start the stub on an ephemeral localhost port. Returns (server, url)."""
    server = ThreadingHTTPServer(("127.0.0.1", 0), StubOllamaHandler)
    port = server.server_address[1]
    import threading

    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, f"http://127.0.0.1:{port}"
