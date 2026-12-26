"""Benchmark runs with one AER-1 receipt for the whole run.

A bench run takes a dataset file of prompts (with optional expected
outputs), runs every prompt against a local model through the Ollama
wrapper's transport, and emits ONE receipt for the run. The receipt's
committed payload binds:

* the model digest, exactly as the Ollama server reported it before
  the run (the same binding every zambo-local receipt carries),
* the dataset file's SHA-256, over the exact bytes of the file,
* every item's input hash (the Section 3.3 commitment of the exact
  chat request payload sent for that item) and output hash (SHA-256 of
  the exact output string's UTF-8 bytes),
* the full output text and the expected text of every item, so a
  checker holding only the receipt can recompute every output hash,
  every match, and the score,
* the score, when expected outputs are provided: matched / scored,
  where a match is exact equality after stripping surrounding
  whitespace from both sides,
* the hardware class, a label the operator supplies (--hardware-class).
  It is committed in the payload and surfaced in the execution context
  as producer-asserted context. zambo-local does not measure the
  hardware; the negative record says so.

A checker holding the dataset file can additionally recompute the
dataset hash and every item's input hash (the item payload shape is
published: {"model", "messages": [{"role": "user", "content":
prompt}], "stream": false, "options": {...}} with the run's options).
`zambo-local verify` runs these recomputations automatically on bench
receipts (the dataset-independent ones) and reports the rest as
committed-but-not-recomputed.

Scoring honesty: an exact-match score measures string equality with
the expected outputs, nothing more. It never measures answer quality,
and a run with no expected outputs carries no score at all.
"""

from __future__ import annotations

import hashlib
import json
import os

from . import __version__
from .canonical import canonical_json, sha256_tag
from .ollama_client import ReceiptedOllama
from .receipt import build_receipt, input_hash_for, now_ts
from .verify import FAIL, NOT_CHECKED, PASS, Check

BENCH_TOOL_NAME = "ollama_bench"

BENCH_NOT_CHECKED = [
    "hardware class: the hardware class recorded in this receipt is "
    "the label the operator supplied; zambo-local did not measure or "
    "attest the hardware",
    "benchmark score meaning: the score is exact string match against "
    "the expected outputs after stripping surrounding whitespace; it "
    "is not a measure of answer quality",
]

NO_SCORE_NOT_CHECKED = (
    "benchmark score: the dataset carried no expected outputs, so no "
    "score was computed for this run"
)


class BenchError(RuntimeError):
    pass


def load_dataset(path: str):
    """Load a bench dataset. Returns (items, file_sha256_tag).

    Format: JSON Lines, one item per line. Each line is either a JSON
    string (the prompt) or a JSON object {"prompt": ..., "expected":
    ...} with "expected" optional. Blank lines are skipped. A file
    whose first non-space character is "[" is read as one JSON array
    of the same item shapes.
    """
    with open(path, "rb") as handle:
        raw = handle.read()
    file_hash = "sha256:" + hashlib.sha256(raw).hexdigest()
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise BenchError(f"dataset {path} is not valid UTF-8: {exc}") from exc
    items: list[dict] = []
    if text.lstrip().startswith("["):
        try:
            array = json.loads(text)
        except json.JSONDecodeError as exc:
            raise BenchError(f"dataset {path} is not valid JSON: {exc}") from exc
        raw_items = array
    else:
        raw_items = []
        for lineno, line in enumerate(text.splitlines(), start=1):
            if not line.strip():
                continue
            try:
                raw_items.append(json.loads(line))
            except json.JSONDecodeError as exc:
                raise BenchError(
                    f"dataset {path} line {lineno} is not valid JSON: {exc}"
                ) from exc
    for index, entry in enumerate(raw_items):
        if isinstance(entry, str):
            items.append({"prompt": entry, "expected": None})
        elif isinstance(entry, dict) and isinstance(entry.get("prompt"), str):
            expected = entry.get("expected")
            if expected is not None and not isinstance(expected, str):
                raise BenchError(
                    f"dataset item {index}: 'expected' must be a string or null"
                )
            items.append({"prompt": entry["prompt"], "expected": expected})
        else:
            raise BenchError(
                f"dataset item {index}: each item must be a string or an "
                "object with a string 'prompt'"
            )
    if not items:
        raise BenchError(f"dataset {path} contains no prompts")
    return items, file_hash


def _match(output: str, expected: str | None):
    if expected is None:
        return None
    return output.strip() == expected.strip()


def run_bench(
    client: ReceiptedOllama,
    *,
    model: str,
    dataset_path: str,
    hardware_class: str,
    options: dict | None = None,
) -> dict:
    """Run a bench dataset and write one receipt. Returns the receipt."""
    items, dataset_hash = load_dataset(dataset_path)
    info = client.model_info(model)
    run_options = dict(options or {})

    item_inputs = []
    item_outputs = []
    scored = 0
    matched = 0
    all_ok = True
    run_started = now_ts()
    for index, item in enumerate(items):
        payload = {
            "model": model,
            "messages": [{"role": "user", "content": item["prompt"]}],
            "stream": False,
        }
        if run_options:
            payload["options"] = run_options
        item_inputs.append(
            {"index": index, "input_hash": input_hash_for(payload)}
        )
        status, response = client.http.post_json(
            "/api/chat", canonical_json(payload)
        )
        if status == 200:
            message = response.get("message") or {}
            output = message.get("content", "")
            item_status = "success"
        else:
            output = ""
            item_status = "error"
            all_ok = False
        match = _match(output, item["expected"]) if item_status == "success" else (
            False if item["expected"] is not None else None
        )
        if item["expected"] is not None:
            scored += 1
            if match:
                matched += 1
        item_outputs.append(
            {
                "index": index,
                "status": item_status,
                "output": output,
                "output_hash": sha256_tag(output.encode("utf-8")),
                "expected": item["expected"],
                "match": match,
            }
        )
    run_completed = now_ts()

    score = None
    if scored:
        score = {
            "matched": matched,
            "scored": scored,
            "fraction": matched / scored,
            "method": "exact match after stripping surrounding whitespace",
        }

    inputs = {
        "bench": {
            "dataset_file": os.path.basename(dataset_path),
            "dataset_sha256": dataset_hash,
            "hardware_class": hardware_class,
            "model": model,
            "options": run_options,
            "items": item_inputs,
        }
    }
    outputs = {"items": item_outputs, "items_run": len(items), "score": score}

    extra_not_checked = list(BENCH_NOT_CHECKED)
    if score is None:
        extra_not_checked.append(NO_SCORE_NOT_CHECKED)

    receipt = build_receipt(
        tool_name=BENCH_TOOL_NAME,
        tool_version=__version__,
        request_payload=inputs,
        request_body=canonical_json(inputs),
        outputs=outputs,
        started_at=run_started,
        completed_at=run_completed,
        step_status="success" if all_ok else "error",
        model_name=info.name,
        model_version=info.version,
        model_digest=info.digest,
        source=f"ollama at {client.base_url}",
        framework_name="zambo-local",
        framework_version=__version__,
        anchor_state="off",
        extra_context={"hardware": {"class": hardware_class}},
        extra_not_checked=extra_not_checked,
    )
    client.store.append(receipt)
    return receipt


def bench_checks(receipt) -> list:
    """Receipt-only recomputations for a bench receipt.

    Recomputes every item's output hash from the committed output text,
    every match from the committed output and expected text, and the
    score from the matches. The dataset hash and the per-item input
    hashes are committed in the payload (covered by the output
    commitment) but cannot be recomputed without the dataset file and
    the item payloads, so they are reported as not checked here.
    """
    checks: list[Check] = []
    payload = None
    try:
        import base64

        payload = json.loads(base64.b64decode(receipt["canonical_bytes"]))
    except Exception:
        payload = None
    if not isinstance(payload, dict):
        checks.append(
            Check("bench_items", FAIL, "bench payload could not be decoded")
        )
        return checks
    inputs = payload.get("inputs") or {}
    bench = inputs.get("bench") or {}
    outputs = payload.get("outputs") or {}
    out_items = outputs.get("items") or []
    in_items = bench.get("items") or []

    problems = []
    if len(in_items) != len(out_items):
        problems.append(
            f"item count differs between inputs ({len(in_items)}) and "
            f"outputs ({len(out_items)})"
        )
    scored = 0
    matched = 0
    for out_item in out_items:
        index = out_item.get("index")
        output = out_item.get("output")
        if not isinstance(output, str):
            problems.append(f"item {index}: output is not a string")
            continue
        if sha256_tag(output.encode("utf-8")) != out_item.get("output_hash"):
            problems.append(f"item {index}: output_hash does not recompute")
        expected = out_item.get("expected")
        match = _match(output, expected)
        if out_item.get("status") == "error" and expected is not None:
            match = False
        if match != out_item.get("match"):
            problems.append(f"item {index}: recorded match does not recompute")
        if expected is not None:
            scored += 1
            if match:
                matched += 1
    if outputs.get("items_run") != len(out_items):
        problems.append("items_run does not equal the number of output items")
    recorded_score = outputs.get("score")
    if scored:
        recomputed = {
            "matched": matched,
            "scored": scored,
            "fraction": matched / scored,
            "method": "exact match after stripping surrounding whitespace",
        }
        if recorded_score != recomputed:
            problems.append("recorded score does not recompute from the items")
    elif recorded_score is not None:
        problems.append("a score is recorded but no item carried an expected output")
    if problems:
        checks.append(Check("bench_items", FAIL, "; ".join(problems)))
    else:
        checks.append(
            Check(
                "bench_items",
                PASS,
                "every item output hash, match, and the run score recompute "
                "from the committed payload",
            )
        )
    checks.append(
        Check(
            "bench_dataset_binding",
            NOT_CHECKED,
            "the dataset hash and per-item input hashes are committed in "
            "the payload and covered by the output commitment; recomputing "
            "them needs the dataset file and the published item payload "
            "shape, which this receipt-only check does not load",
        )
    )
    return checks
