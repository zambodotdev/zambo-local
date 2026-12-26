"""zambo-local: verifiable AER-1 receipts for local model calls.

A small sidecar that sits next to a local model runtime (Ollama and
LM Studio), and writes an AER-1 format receipt for every call: the
exact model, the exact model digest the server reported (Ollama; LM
Studio reports an identifier and no digest, and the receipt says so),
the exact request, and the exact response content, committed with
SHA-256 so anyone can cold-check the record offline. A bench mode
receipts a whole benchmark run in one record.

The issuer of these receipts is the local operator, the machine owner.
Zambo publishes the AER-1 format; Zambo does not issue these receipts.
"""

__version__ = "0.2.1"

from .lmstudio_client import ReceiptedLMStudio  # noqa: E402
from .ollama_client import ReceiptedOllama  # noqa: E402
from .verify import verify_receipt  # noqa: E402

__all__ = [
    "__version__",
    "ReceiptedLMStudio",
    "ReceiptedOllama",
    "verify_receipt",
]
