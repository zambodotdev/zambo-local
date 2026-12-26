# Recipe: receipts for Open WebUI on Ollama

**Status: configuration verified against Open WebUI's own
documentation; not run end to end in zambo-local's build environment**
(Open WebUI is a full application and was not installed there). Every
setting named below is from the Open WebUI docs and docs-verified
guides, checked 2026-12-26. The zambo-local side of the recipe (the
proxy itself) is covered by the package's test suite against a stub
Ollama, including streamed calls.

## The shape

Open WebUI talks to Ollama at a base URL you configure. Point that URL
at the zambo-local proxy instead of at Ollama. Open WebUI notices no
difference; every chat call it makes is receipted on the way through.

```
Open WebUI  ->  zambo-local proxy (:11435)  ->  Ollama (:11434)
```

## Steps

1. Start Ollama as usual (`ollama serve`, port 11434) and pull your
   models.

2. Start the proxy on the same machine:

   ```bash
   pip install zambo-local
   zambo-local proxy --port 11435
   ```

   Leave it running. Receipts accumulate in the default store
   (`~/.zambo-local/receipts.jsonl`).

3. Point Open WebUI's Ollama connection at the proxy. Either way
   works; a connection saved in the UI takes precedence over the
   environment variable, per Open WebUI's docs:

   - Environment, before first start: set
     `OLLAMA_BASE_URL=http://127.0.0.1:11435` (adjust the host part for
     your Docker setup, exactly as you would for Ollama itself:
     `http://host.docker.internal:11435` from a container on Mac or
     Windows, the service name if the proxy runs in your Compose
     project).
   - Or in the UI: Admin Panel > Settings > Connections, and set the
     Ollama API connection URL to the proxy address.

4. Chat as usual. Each chat completion Open WebUI sends is a
   `/api/chat` call through the proxy and lands in the store:

   ```bash
   zambo-local list
   zambo-local verify <receipt-id>
   ```

## What is and is not receipted

- Receipted: `/api/chat` and `/api/generate` calls, streamed or not.
  For streamed chats the receipt commits to the assembled content, and
  the recorded request keeps the client's `stream: true`.
- Not receipted: everything else Open WebUI asks Ollama for, including
  the model list (`/api/tags`), model details, and the embedding calls
  behind document RAG (`/api/embeddings`). Those are forwarded
  untouched. If your record needs to cover retrieval as well as
  generation, that is a gap to know about, stated plainly: today the
  proxy receipts the model's answers, not the retriever's lookups.

## Notes

- The proxy binds 127.0.0.1 and adds no authentication, like Ollama
  itself. Do not expose either port beyond the machine.
- If Open WebUI was already connected to Ollama directly, changing the
  URL only affects new calls; earlier chats have no receipts, and no
  tool can backfill them honestly.
