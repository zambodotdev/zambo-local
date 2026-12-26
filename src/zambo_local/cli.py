"""Command line interface.

  zambo-local chat --model qwen2.5:0.5b --prompt "say hello"
  zambo-local generate --model qwen2.5:0.5b --prompt "say hello"
  zambo-local verify <receipt-id | receipt.json>
  zambo-local list
  zambo-local show <receipt-id>

Verification is fully offline. The chat and generate commands talk only
to the local model server, unless the optional anchor leg is enabled.
"""

from __future__ import annotations

import argparse
import json
import os
import sys

from .anchor import make_anchor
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
        description="Verifiable AER-1 receipts for local model calls (Ollama).",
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
