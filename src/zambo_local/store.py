"""The local receipt store: an append-only JSONL log on the operator's machine.

One receipt per line. Nothing leaves the machine: the store is a plain
file, and the only component that ever talks to a network is the model
server on localhost (plus the optional, off-by-default anchor leg).
"""

from __future__ import annotations

import json
import os


def default_store_path() -> str:
    env = os.environ.get("ZAMBO_LOCAL_STORE")
    if env:
        return env
    return os.path.join(os.path.expanduser("~"), ".zambo-local", "receipts.jsonl")


class ReceiptStore:
    def __init__(self, path: str | None = None):
        self.path = path or default_store_path()

    def append(self, receipt: dict) -> None:
        directory = os.path.dirname(os.path.abspath(self.path))
        os.makedirs(directory, exist_ok=True)
        line = json.dumps(receipt, ensure_ascii=False)
        with open(self.path, "a", encoding="utf-8") as handle:
            handle.write(line + "\n")
            handle.flush()
            os.fsync(handle.fileno())

    def all(self) -> list[dict]:
        if not os.path.exists(self.path):
            return []
        records = []
        with open(self.path, "r", encoding="utf-8") as handle:
            for line in handle:
                line = line.strip()
                if line:
                    records.append(json.loads(line))
        return records

    def get(self, receipt_id: str) -> dict | None:
        for record in self.all():
            if record.get("id") == receipt_id:
                return record
        return None
