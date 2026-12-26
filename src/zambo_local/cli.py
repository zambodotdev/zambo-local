"""Command line interface.

  zambo-local chat --model qwen2.5:0.5b --prompt "say hello"
  zambo-local generate --model qwen2.5:0.5b --prompt "say hello"
  zambo-local lmstudio-chat --model <id> --prompt "say hello"
  zambo-local bench --model qwen2.5:0.5b --dataset prompts.jsonl \
      --hardware-class "laptop cpu-only"
  zambo-local verify <receipt-id | receipt.json>
  zambo-local list
  zambo-local show <receipt-id>

Verification is fully offline. The chat, generate, lmstudio-chat, and
bench commands talk only to the local model server, unless the
optional anchor leg is enabled.
"""

from __future__ import annotations

import argparse
import base64
import json
import os
import sys

from .anchor import make_anchor
from .bench import BENCH_TOOL_NAME, BenchError, bench_checks, run_bench
from .lmstudio_client import DEFAULT_BASE_URL as LMSTUDIO_DEFAULT_BASE_URL
from .lmstudio_client import ReceiptedLMStudio
from .ollama_client import DEFAULT_BASE_URL, OllamaError, ReceiptedOllama
from .store import ReceiptStore, default_store_path
from .verify import format_report, verify_receipt


def _client(args) -> ReceiptedOllama:
    store = ReceiptStore(args.store)
    anchor = None if getattr(args, "no_anchor", False) else make_anchor()
    return ReceiptedOllama(base_url=args.base_url, store=store, anchor=anchor)


def cmd_chat(args) -> int:
    client = _client(args)
    messages = []
    if args.system:
        messages.append({"role": "system", "content": args.system})
    messages.append({"role": "user", "content": args.prompt})
    options = {"num_ctx": args.num_ctx}
    if args.temperature is not None:
        options["temperature"] = args.temperature
    try:
        response, receipt = client.chat(args.model, messages, options=options)
    except OllamaError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    print(response.get("message", {}).get("content", ""))
    print(f"\nreceipt {receipt['id']}", file=sys.stderr)
    print(f"verify: zambo-local verify {receipt['id']}", file=sys.stderr)
    return 0


def cmd_generate(args) -> int:
    client = _client(args)
    options = {"num_ctx": args.num_ctx}
    if args.temperature is not None:
        options["temperature"] = args.temperature
    try:
        response, receipt = client.generate(
            args.model, args.prompt, options=options, system=args.system
        )
    except OllamaError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    print(response.get("response", ""))
    print(f"\nreceipt {receipt['id']}", file=sys.stderr)
    print(f"verify: zambo-local verify {receipt['id']}", file=sys.stderr)
    return 0


def _load_target(target: str, store: ReceiptStore):
    if os.path.isfile(target):
        with open(target, "r", encoding="utf-8") as handle:
            return json.load(handle)
    record = store.get(target)
    if record is not None:
        return record
    return None


def cmd_lmstudio_chat(args) -> int:
    store = ReceiptStore(args.store)
    anchor = None if args.no_anchor else make_anchor()
    client = ReceiptedLMStudio(base_url=args.base_url, store=store, anchor=anchor)
    messages = []
    if args.system:
        messages.append({"role": "system", "content": args.system})
    messages.append({"role": "user", "content": args.prompt})
    try:
        response, receipt = client.chat(
            args.model,
            messages,
            temperature=args.temperature,
            max_tokens=args.max_tokens,
        )
    except OllamaError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    choices = response.get("choices") or []
    content = ""
    if choices:
        content = (choices[0].get("message") or {}).get("content", "")
    print(content)
    print(f"\nreceipt {receipt['id']}", file=sys.stderr)
    print(f"verify: zambo-local verify {receipt['id']}", file=sys.stderr)
    return 0


def cmd_bench(args) -> int:
    # Bench receipts do not run the anchor leg in this version; the
    # receipt's negative record says the anchor was off for the run.
    store = ReceiptStore(args.store)
    client = ReceiptedOllama(base_url=args.base_url, store=store, anchor=None)
    options = {"num_ctx": args.num_ctx}
    if args.temperature is not None:
        options["temperature"] = args.temperature
    try:
        receipt = run_bench(
            client,
            model=args.model,
            dataset_path=args.dataset,
            hardware_class=args.hardware_class,
            options=options,
        )
    except (BenchError, OllamaError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    outputs = json.loads(base64.b64decode(receipt["canonical_bytes"]))["outputs"]
    score = outputs.get("score")
    if score:
        print(
            f"bench: {outputs['items_run']} items, score "
            f"{score['matched']}/{score['scored']} "
            f"({score['fraction']:.3f}) exact match"
        )
    else:
        print(
            f"bench: {outputs['items_run']} items, no expected outputs, "
            "no score computed"
        )
    print(f"receipt {receipt['id']}")
    print(f"verify: zambo-local verify {receipt['id']}")
    return 0


def cmd_proxy(args) -> int:
    from .proxy import serve_proxy

    store = ReceiptStore(args.store)
    server = serve_proxy(port=args.port, upstream=args.base_url, store=store)
    print(
        f"zambo-local proxy listening on http://127.0.0.1:{args.port}, "
        f"forwarding to Ollama at {args.base_url}",
        flush=True,
    )
    print(
        "point your client's Ollama base URL at the proxy; "
        "/api/chat and /api/generate calls are receipted",
        flush=True,
    )
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


def cmd_verify(args) -> int:
    store = ReceiptStore(args.store)
    receipt = _load_target(args.target, store)
    if receipt is None:
        print(
            f"error: no receipt found for {args.target!r} "
            f"(not a file, and not an id in {store.path})",
            file=sys.stderr,
        )
        return 2
    result = verify_receipt(receipt)
    tool = receipt.get("tool") or {}
    if tool.get("name") == BENCH_TOOL_NAME:
        result.checks.extend(bench_checks(receipt))
    print(format_report(receipt, result))
    return 0 if result.passed else 1


def cmd_list(args) -> int:
    store = ReceiptStore(args.store)
    for record in store.all():
        tool = (record.get("tool") or {}).get("name", "?")
        model = ((record.get("execution_context") or {}).get("model") or {}).get(
            "name", "?"
        )
        print(f"{record.get('id')}  {record.get('created_at')}  {tool}  {model}")
    return 0


def cmd_show(args) -> int:
    store = ReceiptStore(args.store)
    receipt = _load_target(args.target, store)
    if receipt is None:
        print(f"error: no receipt found for {args.target!r}", file=sys.stderr)
        return 2
    print(json.dumps(receipt, indent=2, ensure_ascii=False))
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="zambo-local",
        description=(
            "Verifiable AER-1 receipts for local model calls "
            "(Ollama and LM Studio)."
        ),
    )
    parser.add_argument(
        "--store",
        default=None,
        help=f"receipt store path (default: {default_store_path()})",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    def add_call_args(p):
        p.add_argument("--model", required=True)
        p.add_argument("--prompt", required=True)
        p.add_argument("--system", default=None)
        p.add_argument("--temperature", type=float, default=None)
        p.add_argument("--num-ctx", type=int, default=2048)
        p.add_argument("--base-url", default=DEFAULT_BASE_URL)
        p.add_argument("--no-anchor", action="store_true")

    p_chat = sub.add_parser("chat", help="run /api/chat and receipt it")
    add_call_args(p_chat)
    p_chat.set_defaults(func=cmd_chat)

    p_gen = sub.add_parser("generate", help="run /api/generate and receipt it")
    add_call_args(p_gen)
    p_gen.set_defaults(func=cmd_generate)

    p_lms = sub.add_parser(
        "lmstudio-chat",
        help="run an LM Studio /v1/chat/completions call and receipt it",
    )
    p_lms.add_argument("--model", required=True)
    p_lms.add_argument("--prompt", required=True)
    p_lms.add_argument("--system", default=None)
    p_lms.add_argument("--temperature", type=float, default=None)
    p_lms.add_argument("--max-tokens", type=int, default=None)
    p_lms.add_argument("--base-url", default=LMSTUDIO_DEFAULT_BASE_URL)
    p_lms.add_argument("--no-anchor", action="store_true")
    p_lms.set_defaults(func=cmd_lmstudio_chat)

    p_bench = sub.add_parser(
        "bench",
        help="run a prompt dataset against Ollama and receipt the whole run",
    )
    p_bench.add_argument("--model", required=True)
    p_bench.add_argument("--dataset", required=True)
    p_bench.add_argument(
        "--hardware-class",
        required=True,
        help="operator-supplied hardware label, recorded as asserted context",
    )
    p_bench.add_argument("--temperature", type=float, default=None)
    p_bench.add_argument("--num-ctx", type=int, default=2048)
    p_bench.add_argument("--base-url", default=DEFAULT_BASE_URL)
    p_bench.set_defaults(func=cmd_bench)

    p_proxy = sub.add_parser(
        "proxy",
        help="run the receipting proxy for Ollama clients (Open WebUI, AnythingLLM, ...)",
    )
    p_proxy.add_argument("--port", type=int, default=11435)
    p_proxy.add_argument("--base-url", default=DEFAULT_BASE_URL)
    p_proxy.set_defaults(func=cmd_proxy)

    p_verify = sub.add_parser("verify", help="verify a receipt offline")
    p_verify.add_argument("target", help="receipt id in the store, or a receipt JSON file")
    p_verify.set_defaults(func=cmd_verify)

    p_list = sub.add_parser("list", help="list receipts in the store")
    p_list.set_defaults(func=cmd_list)

    p_show = sub.add_parser("show", help="print a full receipt")
    p_show.add_argument("target")
    p_show.set_defaults(func=cmd_show)

    return parser


def main(argv=None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
