"""zambo-local: verifiable AER-1 receipts for local model calls.

A small sidecar that sits next to a local model runtime (Ollama first),
and writes an AER-1 format receipt for every call: the exact model, the
exact model digest the server reported, the exact request, and the exact
response content, committed with SHA-256 so anyone can cold-check the
record offline.

The issuer of these receipts is the local operator, the machine owner.
Zambo publishes the AER-1 format; Zambo does not issue these receipts.
"""

__version__ = "0.1.1"

from .ollama_client import ReceiptedOllama  # noqa: E402
from .verify import verify_receipt  # noqa: E402

__all__ = ["__version__", "ReceiptedOllama", "verify_receipt"]
