# zambo-local

Verifiable receipts for local model calls.

`zambo-local` is a small Python sidecar that sits next to a local model
runtime (Ollama and LM Studio) and writes an [AER-1](https://datatracker.ietf.org/doc/draft-zambo-aer1/)
receipt for every call: the exact model, the exact model digest the server
reported, the exact request, and the exact response content, committed with
SHA-256 so anyone can cold-check the record offline. A bench mode receipts
a whole benchmark run in one record, and a proxy mode receipts the calls
of clients that talk to Ollama themselves (Open WebUI, AnythingLLM, and
anything else that takes an Ollama base URL).

Local models are the one setup with no third-party record at all. A cloud
API keeps logs for you. A model on your own machine leaves nothing behind
that a client, an auditor, or a collaborator can check. A receipt is the
record: what ran, on which exact model build, what it was given, and what
it returned, in a form whose saved result provably was not changed after
the fact.

AER-1 was created by Brennan Zambo, founder of Zambo. The receipts in this package are
issued by the local operator, the machine owner. Zambo publishes the
format; Zambo does not issue these receipts, and the provenance class on
every receipt says so (see the field mapping below).

## Install

```bash
pip install zambo-local
```

No dependencies beyond the Python standard library. Python 3.9 or newer.
You also need a running local model server, which stays a separate
install: Ollama (`ollama serve`) or LM Studio with its local server
started. zambo-local is a client of it, not a bundle.

Pull the model first: `ollama pull qwen2.5:0.5b` (or whichever model you pass to `--model`). If the model has not been pulled, Ollama rejects the call and zambo-local still writes an `error` receipt for it; a call that never reaches the server writes no receipt.

## Use

As a command line tool:

```bash
zambo-local chat --model qwen2.5:0.5b --prompt "say hello in one line"
zambo-local generate --model qwen2.5:0.5b --prompt "the capital of France is"
zambo-local lmstudio-chat --model <identifier-from-/v1/models> --prompt "say hello"
zambo-local bench --model qwen2.5:0.5b --dataset prompts.jsonl --hardware-class "laptop, cpu-only"
zambo-local proxy --port 11435
zambo-local list
zambo-local verify <receipt-id>
```

As a library:

```python
from zambo_local import ReceiptedOllama

client = ReceiptedOllama()  # http://127.0.0.1:11434, default store
response, receipt = client.chat(
    "qwen2.5:0.5b",
    [{"role": "user", "content": "say hello in one line"}],
)
print(response["message"]["content"])
print(receipt["id"], receipt["output_hash"])
```

Receipts are appended to an append-only JSONL store on your machine
(default `~/.zambo-local/receipts.jsonl`; override with the
`ZAMBO_LOCAL_STORE` environment variable or `--store`).

Receipted calls through the wrapper are non-streaming: the wrapper sets
`stream` to false, so the response content the receipt commits to is one
exact, complete string. The proxy (below) accepts streaming calls and
commits to the assembled content.

## LM Studio

LM Studio's local server speaks an OpenAI-compatible API at
`http://127.0.0.1:1234` by default. Start the server in LM Studio's
Developer tab (or `lms server start`), then:

```bash
zambo-local lmstudio-chat --model <identifier> --prompt "say hello in one line"
```

The identifier is the exact `id` the server reports at `GET /v1/models`;
pass the same string you would pass to the API. From Python:

```python
from zambo_local import ReceiptedLMStudio

client = ReceiptedLMStudio()  # http://127.0.0.1:1234, default store
response, receipt = client.chat(
    "<identifier>",
    [{"role": "user", "content": "say hello in one line"}],
)
```

One difference from Ollama, stated plainly: LM Studio does not expose a
weights manifest digest through its API. An LM Studio receipt therefore
binds the model identifier exactly as the server reported it, and no
digest. The receipt's negative record says so, and says the weights file
was not hashed. If LM Studio's optional token authentication is on, set
`ZAMBO_LOCAL_LMSTUDIO_TOKEN` and the wrapper sends it as a bearer token.

## Benchmark runs

`zambo-local bench` runs a prompt set against a local Ollama model and
emits ONE receipt for the whole run. The dataset is a JSON Lines file;
each line is a prompt string, or an object with a `prompt` and an
optional `expected` output:

```jsonl
{"prompt": "Reply with exactly this word and nothing else: apple", "expected": "apple"}
{"prompt": "Name one color in the rainbow."}
```

```bash
zambo-local bench --model qwen2.5:0.5b --dataset prompts.jsonl \
    --hardware-class "laptop, apple silicon, gpu"
```

The run receipt's committed payload binds the model digest the server
reported, the dataset file's SHA-256 over its exact bytes, every item's
input hash and output hash, every item's full output and expected text,
and the score when expected outputs are provided (exact match after
stripping surrounding whitespace; `zambo-local verify` recomputes every
item hash, every match, and the score from the receipt alone). The
hardware class is a label the operator supplies: it is committed in the
payload and surfaced as producer-asserted context, and the negative
record states that zambo-local did not measure the hardware. A score is
a string-equality count, never a measure of answer quality, and the
receipt says that too. `examples/` holds a real bench run, score 3 of
4, with the miss left in.

## The receipting proxy

Some stacks call Ollama themselves and only take a base URL: Open WebUI,
AnythingLLM, most agent frameworks. Run the proxy and point the client's
Ollama base URL at it instead of at Ollama:

```bash
zambo-local proxy --port 11435    # forwards to Ollama at 127.0.0.1:11434
```

The proxy forwards every request and response untouched, and writes a
receipt for each `/api/chat`, `/api/generate`, and
`/v1/chat/completions` call (the last is Ollama's OpenAI-compatible
route, the one several frameworks actually call; its receipts carry
the tool name `openai_chat`), with the same bindings as the direct
wrapper. Streaming calls are relayed chunk by chunk and the receipt
commits to the assembled content. For non-streaming calls the receipt
is written before the response is relayed. Every other path is
forwarded with no receipt. Recipes for the common stacks are in
[`docs/`](docs/): Ollama tool calling, Open WebUI, AnythingLLM, and
CrewAI on local models.

## Verify, offline

```bash
zambo-local verify <receipt-id>        # by id, from the local store
zambo-local verify path/to/receipt.json  # or any receipt file, anywhere
```

Verification needs no network and no account. It follows the procedure in
Section 6 of the draft:

1. the core members are present and well formed,
2. the id is a lowercase, non-nil UUID and `created_at` is a real
   RFC 3339 date and time (impossible dates and leap seconds are rejected),
3. `canonical_bytes` carries the canonical base64 spelling of its bytes,
   and the bytes decode as strict UTF-8,
4. the output commitment recomputes: SHA-256 of the decoded canonical
   bytes equals `output_hash`,
5. the committed payload agrees with the envelope (tool, schema version,
   provenance class),
6. the metadata binding recomputes over the canonical metadata block of
   Section 3.1,
7. the input commitment reproduces from the committed inputs under the
   published byte layout below,
8. the model digest inside the commitment matches the execution context.

Change the stored output by one character and verification fails. The
test suite proves this, including against a tamper that also rewrites
`output_hash` to match (the metadata binding still catches it).

What a pass means, in the draft's own terms: the saved result was not
changed after the fact. It never means the model's answer was right.

## What a receipt binds

Before every call, the wrapper fetches the model's manifest digest from
Ollama's `/api/tags` (and its details from `/api/show`). The receipt then
binds:

- the receipt id and `created_at` (when the record was made),
- the step's `started_at` and `completed_at` (when the call ran),
- the model name and the model digest (`sha256:` plus the manifest digest
  the server reported), committed inside the canonical payload, not only
  in asserted context,
- the prompt commitment: `input_hash`, the SHA-256 of the exact request
  body bytes sent to the server,
- the output commitment: `output_hash`, the SHA-256 of the canonical
  bytes carrying the exact response content,
- a negative record: what was not checked and what was not run, stated on
  the receipt itself (Section 3.4 of the draft).

## Field mapping

The record is an AER-1 receipt at `receipt_schema_version` "0.4". Where a
general AER-1 field had to be specialized for a local model call, the
mapping is:

| Receipt member | AER-1 source | zambo-local value |
| --- | --- | --- |
| `id` | Section 3, core | UUID for this record; sits outside the committed payload, as the draft specifies |
| `receipt_schema_version` | Section 3, core | "0.4" |
| `created_at` | Section 3, core | when the record was made, RFC 3339 with milliseconds, Z |
| `tool` | Section 3, core | `{"name": "ollama_chat"`, `"ollama_generate"`, `"lmstudio_chat"`, `"openai_chat"` (the proxy's OpenAI-compatible route), or `"ollama_bench"`, `"version"`: the zambo-local version, `"scope": "local"}` |
| `provenance_class` | Section 5 | "EXECUTED BY ZAMBO-LOCAL". Section 5 states the first class label names the recording system and another implementation substitutes its own name. The recording system here is zambo-local, not Zambo |
| `canonical_bytes` | Section 4 | canonical base64 of the payload below |
| `output_hash` | Section 4 | "sha256:" plus the SHA-256 of the decoded canonical bytes |
| `metadata_hash` | Section 3.1 | "sha256:" plus the SHA-256 of the canonical metadata block (created_at, id, output_hash, provenance_class, receipt_schema_version, tool) |
| `input_hash` | Section 3.3 | "sha256:" plus the SHA-256 of the exact request body bytes. Published byte layout: the wrapper serializes the request payload once, with the canonical serialization, and sends exactly those bytes; a verifier reproduces the layout from the `inputs` member of the canonical payload with the same serialization |
| `verification_status` | Section 3, core | "verified" at issuance; re-run `zambo-local verify` to check a stored record at any later time |
| `steps` | producer member, as on Zambo's own receipts | one step per receipt: tool, status ("success" or "error"), `started_at`, `completed_at` |
| `execution_context.model` | Section 3.2 | `{"name", "version", "digest"}`: the model name, the parameter size the server reported, and the manifest digest. Producer-asserted context, and the digest is also committed in the payload so the binding does not rest on assertion. LM Studio receipts carry `{"name"}` only (no digest exists to report), plus `execution_context.model_reported_id` with the identifier exactly as `/v1/models` reported it |
| `execution_context.source` | Section 3.2 | "ollama at " or "lm studio at " plus the configured endpoint; proxied calls add "(via the zambo-local proxy)" |
| `execution_context.hardware` | Section 3.2, bench receipts only | `{"class": ...}`: the operator-supplied hardware label from `--hardware-class`. Producer-asserted; also committed in the bench payload |
| `execution_context.framework` | Section 3.2 | `{"name": "zambo-local", "version": ...}` |
| `negative_record` | Section 3.4 | `{"not_checked": [...], "not_run": [...]}`: output correctness, weights authenticity, server identity, sampling reproducibility, and the absence of a signature check, stated plainly |
| `anchor` | optional, producer member | present only when the anchor leg ran; see below |

The canonical payload committed by `output_hash` follows the kit's 0.4
profile:

```json
{
  "inputs": { "...": "the exact request payload object sent to Ollama" },
  "issuer_claims": { "provenance_class": "EXECUTED BY ZAMBO-LOCAL" },
  "model_digest": "sha256:...",
  "outputs": "the exact response content string",
  "receipt_schema_version": "0.4",
  "tool": "ollama_chat"
}
```

Canonical serialization, per Sections 3.1 and 7.1 of the draft: member
names sorted by Unicode code point at every level, no whitespace outside
strings, and string escaping that matches Python's `json.dumps` with
`ensure_ascii=True`. No Unicode normalization is applied at any point.
The package's conformance tests recompute the published kit vector
bound-04 (output hash and metadata hash) exactly.

Two honest limits of the format as applied here:

- A receipt for a server-rejected call (for example, an unknown model)
  is still written, with the step status "error" and the server's error
  as the recorded output. A call that never reached the server (server
  down) raises and writes no receipt, because there is no returned
  result to commit to.
- The model digest is the digest the local server reported. zambo-local
  does not independently hash the weights file on disk, and the receipt's
  negative record says so.

## Privacy

Nothing leaves the machine. The wrapper talks to your local model server
and writes a local file. There is no telemetry, no account, and no phone
home.

One design fact to know before you share a receipt: by design, the
committed payload carries the exact request and the exact response
content, because that is what makes the receipt cold-checkable by a
stranger. A receipt is therefore as sensitive as the conversation it
records. Share receipts the way you would share the chat itself.

## The optional Zambo anchor

Off by default. If you hold a Zambo access key and want a Zambo-side
counterpart for a local receipt, turn the leg on:

```bash
export ZAMBO_LOCAL_ANCHOR=1
export ZAMBO_API_KEY=<your Zambo access key>
```

The wrapper then runs one Zambo job whose call carries the argument the
live Zambo tool schema defines for exactly this purpose:

- `local_receipt_hash`: the local receipt's SHA-256 digest, its
  `output_hash` in the `sha256:`-prefixed form the field accepts
  (pattern `^(sha256:)?[a-fA-F0-9]{64}$`).

What Zambo does with it, in the words of its own served field
description: "Optional caller-reported local AER-1 receipt SHA-256.
With an active Zambo key, the exact supplied digest is bound into this
Zambo receipt's committed result and exposed on its public receipt.
This records a cross-reference; Zambo does not validate or authenticate
the local receipt."

Read that carefully, because it defines exactly what the anchor is and
is not:

- It is a cross-reference. The Zambo receipt for the anchor job names
  the local receipt's digest, and the local receipt names the Zambo
  receipt id under `anchor`. Each points at the other.
- The digest is caller-reported. Zambo takes the value it is given; it
  does not fetch, validate, or authenticate the local receipt.
- The binding is what makes the cross-reference tamper-evident.
  Because the exact digest is bound into the Zambo receipt's committed
  result, the pairing cannot be quietly rewritten afterwards: change
  the local receipt and its digest no longer matches the digest the
  Zambo receipt committed to. Anyone can check that pairing offline
  against the local receipt, and online against the public Zambo
  receipt.
- It proves nothing about the local job beyond what the local receipt
  itself proves. The anchor adds a second, independent record of the
  digest, made at anchor time. It does not upgrade the local receipt
  into a Zambo-issued one.

The returned Zambo receipt id is stored on the local receipt under
`anchor`, together with the digest that was sent and the relationship
line above. Only the digest (as the field) and the local receipt id
(in the job's text) leave the machine, never the prompt, the output, or
the receipt body. A failed anchor never blocks a local call: the
failure is recorded on the receipt and the local receipt stands on its
own.

Status, stated plainly: the `local_receipt_hash` field contract was
verified first-hand against the live Zambo MCP tool list on
2026-12-26: the field is served across the tools with the pattern and
description quoted above, and the transport follows the live
endpoint's rules (one JSON-RPC request per HTTP exchange, session id
carried from the initialize exchange). The keyed live round trip, an
anchor job run with an active Zambo key so the digest lands in a real
Zambo receipt's committed result, has NOT been run from the build
environment: no active key was available (the standing key on file is
trial-expired). The leg is unit-tested against a local stub of the MCP
endpoint speaking the same per-exchange protocol. Treat the live
binding as untested until you have run it with your own active key.

## Worked examples

`examples/` holds full receipts and their verify outputs, so the whole
story can be cold-checked in two minutes:

- `examples/example-receipt.json`: a receipt produced by this package.
- `examples/verify-output.txt`: the output of
  `zambo-local verify examples/example-receipt.json`.
- `examples/bench-prompts.jsonl`, `examples/bench-example-receipt.json`,
  and `examples/bench-verify-output.txt`: a real benchmark run and its
  verification, score included, miss included.
- `examples/README.md`: which kind of run produced each artifact (a
  real local model run, or the labeled stub pipeline), stated plainly.

## Hosted Zambo, a separate product with Zambo-issued receipts

Receipts there are issued by Zambo. Receipts from this package are issued by you, the local operator.

If a call needs tools a local model does not have, the hosted Zambo service runs it at https://zambo.dev/mcp: 154 tools, and the first job is free on select tools: no email, no card. One per network, while daily spots last. After that, a Day Pass is $0.99 for 24 hours, or start the 72-hour free trial with `request_trial`, which needs an email and the email owner's consent; the trial clock starts on the first work call.

## Development

```bash
python -m unittest discover -s tests
```

The suite covers the canonical layer against the published AER-1 kit
vectors, receipt construction, every tamper case that must fail
verification, the full pipelines against faithful local stubs of the
Ollama and LM Studio APIs, tool calling, the receipting proxy
(including streamed calls), bench runs and their recomputation checks,
and the anchor leg against a stub MCP endpoint.

## License

MIT. AER-1 is an open specification: draft-zambo-aer1, by Brennan Zambo,
at the IETF Datatracker.
