"""A receipting proxy for Ollama-compatible clients.

Some local stacks (Open WebUI, AnythingLLM, and anything else that
takes an Ollama base URL) call Ollama themselves; there is no wrapper
call to receipt. The proxy is the sidecar for that shape:

    client  ->  zambo-local proxy  ->  Ollama

Point the client's Ollama base URL at the proxy (default port 11435)
instead of at Ollama (default 11434). The proxy forwards every request
to Ollama untouched, relays every response untouched, and writes an
AER-1 receipt for each /api/chat, /api/generate, and
/v1/chat/completions call, exactly as the direct wrapper does. The
/v1 route is Ollama's OpenAI-compatible API, which is the surface
several frameworks actually call (CrewAI's native provider among
them); its receipts carry the tool name "openai_chat" and bind the
same Ollama-reported model digest, fetched the same way. Every other
path (tags, show, version, embeddings, model management) is forwarded
with no receipt.

What the receipt commits to, precisely:

* inputs: the client's request payload, committed under the same
  canonical layout as every zambo-local receipt. The proxy forwards
  the client's original bytes to Ollama; the commitment covers the
  parsed payload object, whose canonical serialization a verifier
  reproduces from the receipt itself.
* outputs: for a non-streaming call, the exact response content. For a
  streaming call (stream: true), the response is relayed chunk by
  chunk as it arrives, and the receipt commits to the assembled
  content: the concatenation of the streamed fragments (NDJSON chunks
  on the /api routes, server-sent-event data lines on /v1), which is
  the same complete string a non-streaming call would have returned,
  plus any tool_calls the model returned. The request payload
  recorded in the receipt keeps the client's stream: true, so the
  record shows the call was streamed.
* the model digest, fetched from Ollama before the call and bound
  inside the commitment, as with the direct wrapper. It is the digest
  the server reported; the weights file was not independently hashed.

For non-streaming calls the receipt is written before the response
is relayed, so the record exists before the client can act on the
answer. A call that never reaches Ollama (proxy up, server down) gets
a 502 and no receipt, the same rule the direct wrapper follows. A
rejection Ollama does answer is receipted with the error as the
recorded output.

The proxy adds no authentication of its own and is meant for
localhost, like the servers it sits between.
"""

from __future__ import annotations

import http.client
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse

from . import __version__
from .canonical import canonical_json
from .ollama_client import DEFAULT_BASE_URL, ReceiptedOllama, _chat_output, _generate_output
from .receipt import build_receipt, now_ts
from .store import ReceiptStore

DEFAULT_PROXY_PORT = 11435
_RECEIPTED_PATHS = {
    "/api/chat": "ollama_chat",
    "/api/generate": "ollama_generate",
    "/v1/chat/completions": "openai_chat",
}


class ReceiptingProxy:
    def __init__(
        self,
        upstream: str = DEFAULT_BASE_URL,
        store: ReceiptStore | None = None,
    ):
        self.upstream = upstream.rstrip("/")
        self.store = store if store is not None else ReceiptStore()
        # Used for model facts (digest fetch) and the store; its own
        # call path is not used, the proxy forwards client bytes itself.
        self.client = ReceiptedOllama(base_url=self.upstream, store=self.store)

    def _connect(self) -> http.client.HTTPConnection:
        parsed = urlparse(self.upstream)
        host = parsed.hostname or "127.0.0.1"
        port = parsed.port or (443 if parsed.scheme == "https" else 80)
        if parsed.scheme == "https":
            return http.client.HTTPSConnection(host, port, timeout=600.0)
        return http.client.HTTPConnection(host, port, timeout=600.0)

    def forward_raw(self, method: str, path: str, body: bytes | None):
        """Forward a request untouched. Returns (status, headers, raw)."""
        conn = self._connect()
        try:
            conn.request(
                method,
                path,
                body=body,
                headers={"Content-Type": "application/json"},
            )
            response = conn.getresponse()
            raw = response.read()
            return response.status, response.getheaders(), raw
        finally:
            conn.close()


def _openai_chat_output(response: dict):
    """Output extraction for the OpenAI-compatible response shape.

    Mirrors the Ollama chat rule: content string normally, the full
    message object when the response carries tool_calls.
    """
    choices = response.get("choices") or []
    if not choices:
        return ""
    message = choices[0].get("message") or {}
    if message.get("tool_calls"):
        return message
    return message.get("content", "")


def _assembled_output(path: str, fragments: list, tool_calls):
    if path == "/api/generate":
        return "".join(fragments)
    content = "".join(fragments)
    if tool_calls:
        return {"role": "assistant", "content": content, "tool_calls": tool_calls}
    return content


def make_handler(proxy: ReceiptingProxy):
    class ProxyHandler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *args):  # keep the terminal readable
            pass

        # -- helpers -----------------------------------------------------

        def _read_body(self) -> bytes:
            length = int(self.headers.get("Content-Length") or 0)
            return self.rfile.read(length) if length else b""

        def _relay_raw(self, status, headers, raw):
            self.send_response(status)
            for name, value in headers:
                if name.lower() in ("content-length", "transfer-encoding", "connection"):
                    continue
                self.send_header(name, value)
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            if raw:
                self.wfile.write(raw)

        def _send_json(self, obj, status):
            raw = json.dumps(obj).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        # -- verbs ---------------------------------------------------------

        def do_GET(self):
            self._passthrough("GET", None)

        def do_PUT(self):
            self._passthrough("PUT", self._read_body())

        def do_DELETE(self):
            self._passthrough("DELETE", self._read_body())

        def do_POST(self):
            body = self._read_body()
            tool_name = _RECEIPTED_PATHS.get(self.path)
            payload = None
            if tool_name is not None:
                try:
                    payload = json.loads(body.decode("utf-8"))
                except (ValueError, UnicodeDecodeError):
                    payload = None
            if tool_name is None or not isinstance(payload, dict):
                self._passthrough("POST", body)
                return
            self._receipted_post(tool_name, payload, body)

        # -- paths ---------------------------------------------------------

        def _passthrough(self, method, body):
            try:
                status, headers, raw = proxy.forward_raw(method, self.path, body)
            except OSError as exc:
                self._send_json(
                    {"error": f"zambo-local proxy cannot reach Ollama at {proxy.upstream}: {exc}"},
                    status=502,
                )
                return
            self._relay_raw(status, headers, raw)

        def _receipted_post(self, tool_name, payload, body):
            model = payload.get("model")
            info = None
            if isinstance(model, str):
                try:
                    info = proxy.client.model_info(model)
                except Exception:
                    info = None
            started_at = now_ts()
            conn = proxy._connect()
            try:
                conn.request(
                    "POST",
                    self.path,
                    body=body,
                    headers={"Content-Type": "application/json"},
                )
                response = conn.getresponse()
            except OSError as exc:
                conn.close()
                self._send_json(
                    {"error": f"zambo-local proxy cannot reach Ollama at {proxy.upstream}: {exc}"},
                    status=502,
                )
                return
            status = response.status
            streaming = bool(payload.get("stream")) and status == 200
            fragments: list[str] = []
            tool_calls = None
            pending_relay = None
            if streaming:
                self.send_response(status)
                content_type = response.getheader("Content-Type") or "application/x-ndjson"
                self.send_header("Content-Type", content_type)
                self.send_header("Connection", "close")
                self.end_headers()
                self.close_connection = True
                while True:
                    line = response.readline()
                    if not line:
                        break
                    self.wfile.write(line)
                    self.wfile.flush()
                    text = line.decode("utf-8", errors="replace").strip()
                    if self.path == "/v1/chat/completions":
                        # Server-sent events: "data: {json}" lines, a
                        # closing "data: [DONE]", blank-line separators.
                        if not text.startswith("data:"):
                            continue
                        data = text[len("data:"):].strip()
                        if data == "[DONE]":
                            continue
                        try:
                            chunk = json.loads(data)
                        except ValueError:
                            continue
                        choices = chunk.get("choices") or []
                        if not choices:
                            continue
                        delta = choices[0].get("delta") or {}
                        fragments.append(delta.get("content") or "")
                        if delta.get("tool_calls"):
                            if tool_calls is None:
                                tool_calls = []
                            tool_calls.extend(delta["tool_calls"])
                        continue
                    try:
                        chunk = json.loads(text)
                    except ValueError:
                        continue
                    if self.path == "/api/chat":
                        message = chunk.get("message") or {}
                        fragments.append(message.get("content", ""))
                        if message.get("tool_calls"):
                            tool_calls = message["tool_calls"]
                    else:
                        fragments.append(chunk.get("response", ""))
                completed_at = now_ts()
                if self.path == "/v1/chat/completions" and tool_calls:
                    # SSE tool calls arrive as delta fragments, not as
                    # complete call objects; the record names them as
                    # the fragments they are.
                    outputs = {
                        "role": "assistant",
                        "content": "".join(fragments),
                        "tool_calls_deltas": tool_calls,
                    }
                else:
                    outputs = _assembled_output(self.path, fragments, tool_calls)
                step_status = "success"
            else:
                raw = response.read()
                headers = response.getheaders()
                completed_at = now_ts()
                # The receipt is appended BEFORE the response is
                # relayed, so the record exists before the client can
                # act on the answer.
                pending_relay = (status, headers, raw)
                try:
                    parsed = json.loads(raw.decode("utf-8")) if raw else {}
                except (ValueError, UnicodeDecodeError):
                    parsed = {"raw": raw.decode("utf-8", errors="replace")}
                if status == 200:
                    if self.path == "/api/chat":
                        outputs = _chat_output(parsed)
                    elif self.path == "/v1/chat/completions":
                        outputs = _openai_chat_output(parsed)
                    else:
                        outputs = _generate_output(parsed)
                    step_status = "success"
                else:
                    outputs = parsed
                    step_status = "error"
            conn.close()
            receipt = build_receipt(
                tool_name=tool_name,
                tool_version=__version__,
                request_payload=payload,
                request_body=canonical_json(payload),
                outputs=outputs,
                started_at=started_at,
                completed_at=completed_at,
                step_status=step_status,
                model_name=info.name if info else (model if isinstance(model, str) else None),
                model_version=info.version if info else None,
                model_digest=info.digest if info else None,
                source=f"ollama at {proxy.upstream} (via the zambo-local proxy)",
                framework_name="zambo-local",
                framework_version=__version__,
                anchor_state="off",
            )
            proxy.store.append(receipt)
            if pending_relay is not None:
                self._relay_raw(*pending_relay)

    return ProxyHandler


def serve_proxy(
    port: int = DEFAULT_PROXY_PORT,
    upstream: str = DEFAULT_BASE_URL,
    store: ReceiptStore | None = None,
) -> ThreadingHTTPServer:
    proxy = ReceiptingProxy(upstream=upstream, store=store)
    server = ThreadingHTTPServer(("127.0.0.1", port), make_handler(proxy))
    return server
