"""A receipting wrapper around a local Ollama server.

For every /api/chat and /api/generate call the wrapper:

1. fetches the model's manifest digest from /api/tags (and its details
   from /api/show) BEFORE the call,
2. builds the request payload, serializes it once, and sends exactly
   those bytes (they are the bytes the input commitment covers),
3. records start and finish timestamps around the call,
4. builds an AER-1 receipt committing to the exact request payload and
   the exact response content, binds the model digest inside the
   commitment, and appends the receipt to the local store.

Receipted calls are non-streaming (stream is set to false), so the
response content the receipt commits to is one exact, complete string.

Transport uses http.client directly against the configured endpoint,
which is a localhost address in normal use: no proxy is consulted and no
data leaves the machine.
"""

from __future__ import annotations

import http.client
import json
from urllib.parse import urlparse

from . import __version__
from .canonical import canonical_json
from .receipt import build_receipt, now_ts
from .store import ReceiptStore

DEFAULT_BASE_URL = "http://127.0.0.1:11434"


class OllamaError(RuntimeError):
    pass


class OllamaHTTP:
    def __init__(self, base_url: str = DEFAULT_BASE_URL, timeout: float = 600.0):
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout

    def _headers(self) -> dict:
        """Request headers; subclasses (LM Studio) extend this hook."""
        return {"Content-Type": "application/json"}

    def _request(self, method: str, path: str, body: bytes | None = None):
        parsed = urlparse(self.base_url)
        host = parsed.hostname or "127.0.0.1"
        port = parsed.port or (443 if parsed.scheme == "https" else 80)
        if parsed.scheme == "https":
            conn = http.client.HTTPSConnection(host, port, timeout=self.timeout)
        else:
            conn = http.client.HTTPConnection(host, port, timeout=self.timeout)
        headers = self._headers()
        try:
            conn.request(method, path, body=body, headers=headers)
            response = conn.getresponse()
            raw = response.read()
            status = response.status
        except OSError as exc:
            raise OllamaError(
                f"cannot reach the Ollama server at {self.base_url}: {exc}"
            ) from exc
        finally:
            conn.close()
        try:
            parsed_body = json.loads(raw.decode("utf-8")) if raw else {}
        except (ValueError, UnicodeDecodeError):
            parsed_body = {"raw": raw.decode("utf-8", errors="replace")}
        return status, parsed_body

    def get_json(self, path: str):
        status, body = self._request("GET", path)
        if status != 200:
            raise OllamaError(f"GET {path} returned {status}: {body}")
        return body

    def post_json(self, path: str, body: bytes):
        return self._request("POST", path, body=body)


def normalize_digest(raw) -> str | None:
    """Normalize an Ollama manifest digest to the AER-1 "sha256:" spelling."""
    if not isinstance(raw, str) or not raw:
        return None
    value = raw.strip().lower()
    for prefix in ("sha256:", "sha256-"):
        if value.startswith(prefix):
            value = value[len(prefix):]
            break
    if len(value) == 64 and all(c in "0123456789abcdef" for c in value):
        return "sha256:" + value
    return None


class ModelInfo:
    def __init__(self, name, digest=None, version=None):
        self.name = name
        self.digest = digest
        self.version = version


class ReceiptedOllama:
    """Ollama client that writes an AER-1 receipt for every call."""

    def __init__(
        self,
        base_url: str = DEFAULT_BASE_URL,
        store: ReceiptStore | None = None,
        anchor=None,
    ):
        self.http = OllamaHTTP(base_url)
        self.base_url = self.http.base_url
        self.store = store if store is not None else ReceiptStore()
        # anchor: optional callable(receipt) -> dict | None, supplied by the
        # anchor leg. None means the anchor leg is off.
        self.anchor = anchor

    # -- model facts, fetched before the call ------------------------------

    def model_info(self, model: str) -> ModelInfo:
        digest = None
        try:
            tags = self.http.get_json("/api/tags")
            for entry in tags.get("models", []):
                names = {entry.get("name"), entry.get("model")}
                if model in names or (model + ":latest") in names:
                    digest = normalize_digest(entry.get("digest"))
                    break
        except OllamaError:
            digest = None
        version = None
        try:
            show = self.http.post_json(
                "/api/show", canonical_json({"name": model})
            )[1]
            details = show.get("details") or {}
            version = details.get("parameter_size") or details.get("family")
        except OllamaError:
            version = None
        return ModelInfo(name=model, digest=digest, version=version)

    # -- receipted calls ----------------------------------------------------

    def chat(
        self,
        model: str,
        messages: list,
        options: dict | None = None,
        tools: list | None = None,
    ):
        """Run /api/chat and receipt it. Returns (response, receipt).

        When `tools` is given (Ollama's tool definitions for tool
        calling), it rides in the request payload, so the receipt's
        input commitment covers the exact tool definitions the model
        was offered, and the response the receipt commits to includes
        any tool_calls the model returned.
        """
        payload: dict = {"model": model, "messages": messages, "stream": False}
        if options:
            payload["options"] = options
        if tools:
            payload["tools"] = tools
        return self._call("/api/chat", "ollama_chat", model, payload, _chat_output)

    def generate(self, model: str, prompt: str, options: dict | None = None,
                 system: str | None = None):
        """Run /api/generate and receipt it. Returns (response, receipt)."""
        payload: dict = {"model": model, "prompt": prompt, "stream": False}
        if system:
            payload["system"] = system
        if options:
            payload["options"] = options
        return self._call(
            "/api/generate", "ollama_generate", model, payload, _generate_output
        )

    def _call(self, path, tool_name, model, payload, extract_output):
        info = self.model_info(model)
        body = canonical_json(payload)
        started_at = now_ts()
        status, response = self.http.post_json(path, body)
        completed_at = now_ts()
        if status == 200:
            outputs = extract_output(response)
            step_status = "success"
        else:
            # The server answered and rejected the call: receipt the
            # rejection, with the server's error as the recorded output.
            outputs = response
            step_status = "error"
        receipt = build_receipt(
            tool_name=tool_name,
            tool_version=__version__,
            request_payload=payload,
            request_body=body,
            outputs=outputs,
            started_at=started_at,
            completed_at=completed_at,
            step_status=step_status,
            model_name=info.name,
            model_version=info.version,
            model_digest=info.digest,
            source=f"ollama at {self.base_url}",
            framework_name="zambo-local",
            framework_version=__version__,
            anchor_state="off" if self.anchor is None else "attempted",
        )
        if self.anchor is not None:
            try:
                anchor_result = self.anchor(receipt)
            except Exception as exc:  # the anchor leg never blocks local work
                anchor_result = {
                    "schema_version": "zambo-local-anchor/1",
                    "status": "failed",
                    "detail": f"anchor leg raised: {exc}",
                }
            if anchor_result is not None:
                receipt["anchor"] = anchor_result
        self.store.append(receipt)
        if status != 200:
            raise OllamaError(
                f"{path} returned {status}: {response} "
                f"(rejection receipted as {receipt['id']})"
            )
        return response, receipt


def _chat_output(response: dict):
    message = response.get("message") or {}
    if message.get("tool_calls"):
        # A tool-calling response carries its result in tool_calls, not
        # in content. Commit to the full message so the recorded output
        # is exactly what the model returned.
        return message
    return message.get("content", "")


def _generate_output(response: dict):
    return response.get("response", "")
