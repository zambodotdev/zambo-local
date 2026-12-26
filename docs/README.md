# Recipes: add receipts to your local agent

One recipe per stack. Each was checked the way its header says:
commands and settings verified against the tool's own documentation,
and run for real where the stack could run in zambo-local's build
environment. A recipe that was not run says so at the top and claims
nothing stronger.

| Recipe | Stack | How receipts attach | Status |
| --- | --- | --- | --- |
| [ollama-tool-calling.md](ollama-tool-calling.md) | Ollama, your own agent loop | `ReceiptedOllama.chat(..., tools=...)` wraps each call | Run for real (Ollama 0.13.5, qwen2.5:0.5b) |
| [open-webui.md](open-webui.md) | Open WebUI on Ollama | Point Open WebUI's Ollama URL at the zambo-local proxy | Configuration verified against Open WebUI's docs; not run |
| [anythingllm.md](anythingllm.md) | AnythingLLM on Ollama | Point the Ollama Base URL at the zambo-local proxy | Configuration verified against AnythingLLM's docs; not run |
| [crewai-local-models.md](crewai-local-models.md) | CrewAI on local Ollama | Point the crew LLM's `base_url` at the zambo-local proxy | Run for real (CrewAI 1.15.54, Ollama 0.13.5, qwen2.5:0.5b) |

The common idea: a receipt is written at the moment of the call, by
the machine doing the work, and verification is offline arithmetic.
What a receipt proves, and what it does not, is in the main
[README](../README.md).
