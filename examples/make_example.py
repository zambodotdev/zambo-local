"""Regenerate the example artifacts in this folder.

Usage:
  python examples/make_example.py --base-url http://127.0.0.1:11434 \
      --model qwen2.5:0.5b --kind "real local model run (Ollama)"

With no arguments it runs against the labeled stub pipeline instead:

  python examples/make_example.py

Either way it writes example-receipt.json, verify-output.txt, and a
README.md in this folder stating plainly which kind of run produced
them. Never relabel a stub run as a model run.
"""

import argparse
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src"))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "tests"))

from zambo_local.ollama_client import ReceiptedOllama  # noqa: E402
from zambo_local.store import ReceiptStore  # noqa: E402
from zambo_local.verify import format_report, verify_receipt  # noqa: E402


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--base-url", default=None)
    parser.add_argument("--model", default=None)
    parser.add_argument("--kind", default=None)
    args = parser.parse_args()

    here = os.path.dirname(os.path.abspath(__file__))
    store = ReceiptStore(os.path.join(here, ".example-store.jsonl"))

    if args.base_url:
        client = ReceiptedOllama(base_url=args.base_url, store=store)
        model = args.model
        kind = args.kind or "real local model run"
    else:
        from stub_ollama import STUB_MODEL, serve_in_thread

        server, url = serve_in_thread()
        client = ReceiptedOllama(base_url=url, store=store)
        model = STUB_MODEL
        kind = "stub pipeline run (no real model): the Ollama API is stubbed"

    response, receipt = client.chat(
        model,
        [{"role": "user", "content": "In one sentence, what is a verifiable receipt?"}],
        options={"num_ctx": 512, "temperature": 0},
    )

    receipt_path = os.path.join(here, "example-receipt.json")
    with open(receipt_path, "w", encoding="utf-8") as handle:
        json.dump(receipt, handle, indent=2, ensure_ascii=False)
        handle.write("\n")

    result = verify_receipt(receipt)
    report = format_report(receipt, result)
    with open(os.path.join(here, "verify-output.txt"), "w", encoding="utf-8") as handle:
        handle.write(report + "\n")

    model_output = response.get("message", {}).get("content", "")
    with open(os.path.join(here, "README.md"), "w", encoding="utf-8") as handle:
        handle.write(
            "# Example receipt\n\n"
            f"Produced by: {kind}.\n\n"
            f"Model: {model}\n\n"
            f"Receipt id: {receipt['id']}\n\n"
            f"Model output: {model_output}\n\n"
            "Cold-check it yourself, offline:\n\n"
            "```bash\n"
            "zambo-local verify examples/example-receipt.json\n"
            "```\n\n"
            "The expected output is in verify-output.txt. Change any "
            "character of the stored output inside the receipt and the "
            "verdict flips to FAIL.\n"
        )
    print(f"wrote {receipt_path}")
    print(report)
    return 0 if result.passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
