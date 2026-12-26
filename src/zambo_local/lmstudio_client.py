"""A receipting wrapper around a local LM Studio server.

LM Studio's local server exposes an OpenAI-compatible API (default
http://127.0.0.1:1234): GET /v1/models lists the models the server can
serve, and POST /v1/chat/completions runs a chat call. For every call
the wrapper:

1. fetches the model list from /v1/models BEFORE the call and records
   the model identifier exactly as the server reports it,
2. builds the request payload, serializes it once, and sends exactly
   those bytes (they are the bytes the input commitment covers),
3. records start and finish timestamps around the call,
4. builds an AER-1 receipt committing to the exact request payload and
   the exact response content, and appends it to the local store.

Model identity, stated plainly: LM Studio does not expose a weights
manifest digest through its API. The receipt therefore binds the model
identifier the server reported, and no digest. The negative record on
every LM Studio receipt says so: the recorded model identity is
server-reported, and the weights file on disk was not hashed. This is
the same honesty rule the Ollama leg follows (there the server does
report a manifest digest, and the receipt binds that reported value);
the difference is only in what the server offers.

Receipted calls are non-streaming (stream is set to false), so the
response content the receipt commits to is one exact, complete string.

Transport uses http.client directly against the configured endpoint,
which is a localhost address in normal use: no proxy is consulted and
no data leaves the machine. If the server has LM Studio's optional
token authentication turned on, set the ZAMBO_LOCAL_LMSTUDIO_TOKEN
environment variable; the wrapper sends it as a bearer token.
"""

from __future__ import annotations

import os

from . import __version__
from .canonical import canonical_json
from .ollama_client import OllamaError, OllamaHTTP
from .receipt import build_receipt, now_ts
from .store import ReceiptStore

DEFAULT_BASE_URL = "http://127.0.0.1:1234"

LMSTUDIO_NOT_CHECKED = [
    "model identity: the recorded model identifier is the identifier "
    "the LM Studio server reported through its API; LM Studio does not "
    "expose a weights manifest digest, so no digest is bound in this "
    "receipt and the weights file on disk was not hashed by zambo-local",
]


class LMStudioHTTP(OllamaHTTP):
    """The shared local HTTP transport, plus LM Studio's optional token."""

    def __init__(self, base_url: str = DEFAULT_BASE_URL, timeout: float = 600.0):
        super().__init__(base_url, timeout)
        self.token = os.environ.get("ZAMBO_LOCAL_LMSTUDIO_TOKEN") or None

    def _headers(self) -> dict:
        headers = super()._headers()
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        return headers


class LMStudioModelInfo:
    def __init__(self, name, reported_id=None):
        self.name = name
        # The identifier exactly as /v1/models reported it, or None when
        # the server did not list the requested model.
        self.reported_id = reported_id
        # LM Studio reports no manifest digest and no parameter size
        # through this API; both stay None on purpose.
        self.digest = None
        self.version = None


class ReceiptedLMStudio:
    """LM Studio client that writes an AER-1 receipt for every call."""

    def __init__(
        self,
        base_url: str = DEFAULT_BASE_URL,
        store: ReceiptStore | None = None,
        anchor=None,
    ):
        self.http = LMStudioHTTP(base_url)
        self.base_url = self.http.base_url
        self.store = store if store is not None else ReceiptStore()
        self.anchor = anchor

    # -- model facts, fetched before the call ------------------------------

    def model_info(self, model: str) -> LMStudioModelInfo:
        reported_id = None
        try:
            listing = self.http.get_json("/v1/models")
            for entry in listing.get("data", []):
                if entry.get("id") == model:
                    reported_id = entry.get("id")
                    break
        except OllamaError:
            reported_id = None
        return LMStudioModelInfo(name=model, reported_id=reported_id)

    # -- receipted calls ----------------------------------------------------

    def chat(
        self,
        model: str,
        messages: list,
        temperature: float | None = None,
        max_tokens: int | None = None,
    ):
        """Run /v1/chat/completions and receipt it. Returns (response, receipt)."""
        payload: dict = {"model": model, "messages": messages, "stream": False}
        if temperature is not None:
            payload["temperature"] = temperature
        if max_tokens is not None:
            payload["max_tokens"] = max_tokens
        return self._call("/v1/chat/completions", "lmstudio_chat", model, payload)

    def _call(self, path, tool_name, model, payload):
        info = self.model_info(model)
        body = canonical_json(payload)
        started_at = now_ts()
        status, response = self.http.post_json(path, body)
        completed_at = now_ts()
        if status == 200:
            outputs = _chat_output(response)
            step_status = "success"
        else:
            # The server answered and rejected the call: receipt the
            # rejection, with the server's error as the recorded output.
            outputs = response
            step_status = "error"
        extra_context: dict = {}
        if info.reported_id is not None:
            extra_context["model_reported_id"] = info.reported_id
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
            model_version=None,
            model_digest=None,
            source=f"lm studio at {self.base_url}",
            framework_name="zambo-local",
            framework_version=__version__,
            anchor_state="off" if self.anchor is None else "attempted",
            extra_context=extra_context,
            extra_not_checked=list(LMSTUDIO_NOT_CHECKED),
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
    choices = response.get("choices") or []
    if choices:
        message = choices[0].get("message") or {}
        return message.get("content", "")
    return ""
