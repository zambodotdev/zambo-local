# Recipe: receipts for AnythingLLM on Ollama

**Status: configuration verified against AnythingLLM's documentation
and docs-based guides; not run end to end in zambo-local's build
environment** (AnythingLLM was not installed there). Every setting
named below was checked 2026-12-26. The zambo-local side of the recipe
(the proxy itself) is covered by the package's test suite against a
stub Ollama, including streamed calls.

## The shape

AnythingLLM's Ollama provider takes a base URL. Point it at the
zambo-local proxy instead of at Ollama. Workspace chats and agent runs
that go through the Ollama provider are receipted on the way through.

```
AnythingLLM  ->  zambo-local proxy (:11435)  ->  Ollama (:11434)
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

3. In AnythingLLM: Settings > AI Providers > LLM, choose **Ollama**,
   open **Show advanced settings**, and set **Ollama Base URL** to the
   proxy address:

   - Desktop app, same machine: `http://127.0.0.1:11435`
   - Docker on Mac or Windows: `http://host.docker.internal:11435`
   - Docker on Linux: the host address you would use for Ollama
     itself (for example `http://172.17.0.1:11435`), with the proxy
     reachable there.

   The model dropdown should fill with your pulled models, which also
   proves the path through the proxy works: the model list request is
   forwarded like everything else. Pick your model and save.

4. Chat in a workspace as usual. Each chat call lands in the store:

   ```bash
   zambo-local list
   zambo-local verify <receipt-id>
   ```

## What is and is not receipted

- Receipted: `/api/chat` and `/api/generate` calls from the Ollama
  provider, streamed or not. For streamed chats the receipt commits to
  the assembled content.
- Not receipted: the model list and other management calls, and
  embedding calls. Note that AnythingLLM's embedder is a separate
  provider setting from the LLM provider: if you also point the
  Ollama embedder at the proxy, its `/api/embeddings` calls are
  forwarded untouched and unreceipted. Today the proxy receipts the
  model's answers, not the embedder's vectors, and this recipe does
  not claim otherwise.

## Notes

- AnythingLLM caches the provider settings when you save them; if you
  change the base URL, save and start a new chat thread to be sure the
  new path is in use.
- The proxy binds 127.0.0.1 and adds no authentication, like Ollama
  itself. AnythingLLM's Ollama **Authentication Token** field is for
  Ollama behind a token-checking reverse proxy; the zambo-local proxy
  is not one, so leave the token empty for this setup.
