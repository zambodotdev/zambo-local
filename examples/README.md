# Example receipt

Produced by: real local model run (Ollama 0.13.5, qwen2.5:0.5b, CPU, in the build VM).

Model: qwen2.5:0.5b

Receipt id: 91fe72c2-e025-4eda-b7bb-1188c98a922f

Model output: A verifiable receipt is a document that can be checked and verified to ensure its authenticity and accuracy.

Cold-check it yourself, offline:

```bash
zambo-local verify examples/example-receipt.json
```

The expected output is in verify-output.txt. Change any character of the stored output inside the receipt and the verdict flips to FAIL.

# Example benchmark receipt

Produced by: a real bench run (zambo-local 0.2.0, Ollama 0.13.5, qwen2.5:0.5b, CPU-only cloud VM), 2026-12-26.

Dataset: bench-prompts.jsonl (5 prompts, 4 with expected outputs). Hardware class recorded: "cloud VM, CPU-only" (operator-supplied label, as the receipt's negative record states).

Receipt id: 2210a95e-87b9-4fde-8ccd-07da5d803f02

Score: 3 of 4 exact matches. The miss is real: the model answered "Keller" where "Haus" was expected. The receipt does not assert the score, it commits to every item's output so the score recomputes from the record itself.

Cold-check it yourself, offline:

```bash
zambo-local verify examples/bench-example-receipt.json
```

The expected output is in bench-verify-output.txt. It includes the bench checks: every item's output hash, match, and the run score recomputed from the committed payload. Change any item's stored output and the verdict flips to FAIL.
