# Recipe: receipts for CrewAI on local models

**Status: run for real.** The crew below ran in zambo-local's build
environment on 2026-12-26: CrewAI 1.15.54 (with litellm 1.115.1,
which this CrewAI version lazy-loads for LLM calls) against Ollama
0.13.5 and qwen2.5:0.5b, through the zambo-local proxy. The receipt it
produced is named below.

## The shape

CrewAI agents call their LLM through CrewAI's provider layer. For an
`ollama/...` model, this CrewAI version routes through its native
OpenAI provider and speaks to Ollama's OpenAI-compatible endpoint,
`/v1/chat/completions`, at the `base_url` you give it. So the
receipting point is the same proxy as the other recipes: give the LLM
the proxy's address as its base URL, and every model call is receipted
on the way through (tool name `openai_chat`, with the Ollama-reported
model digest bound as usual).

```
CrewAI  ->  zambo-local proxy (:11435)  ->  Ollama (:11434)
```

## Steps

1. Start Ollama (`ollama serve`, port 11434), pull your model, and
   start the proxy:

   ```bash
   pip install zambo-local
   zambo-local proxy --port 11435
   ```

2. Install CrewAI in your project environment. On this CrewAI version,
   litellm is loaded lazily at LLM-call time; if your environment does
   not already carry it, install it too:

   ```bash
   pip install crewai litellm
   ```

3. Point the crew's LLM at the proxy:

   ```python
   import os

   os.environ.setdefault("CREWAI_DISABLE_TELEMETRY", "true")

   from crewai import LLM, Agent, Crew, Task

   llm = LLM(
       model="ollama/qwen2.5:0.5b",
       base_url="http://127.0.0.1:11435",
       temperature=0,
   )

   writer = Agent(
       role="One-line writer",
       goal="Write exactly one short line on the topic you are given",
       backstory="You write single lines, plainly, and nothing more.",
       llm=llm,
   )
   task = Task(
       description="Write one line, at most twelve words, about why a "
       "receipt matters for AI agent work.",
       expected_output="One line of text, at most twelve words.",
       agent=writer,
   )
   result = Crew(agents=[writer], tasks=[task]).kickoff()
   print(result.raw)
   ```

4. Check the record:

   ```bash
   zambo-local list
   zambo-local verify <receipt-id>
   ```

## What actually happened when this ran

The crew completed and returned "A receipt contains all transaction
details and payments made by an AI agent." (Thirteen words against a
twelve-word ask; small models round up, and the receipt records what
the model actually did, which is the point.) The run made one model
call, and the proxy wrote one receipt for it:
`27b68d69-f8cf-4cba-af12-465b963b619d`, tool `openai_chat`, verify
PASS. A crew that iterates (tool calls, retries, multiple agents)
produces one receipt per model call, in order, in the same store.

Two environment facts from the run, both worth knowing before you
debug them yourself:

- The first attempt, pointed at Ollama directly, produced no receipt
  at all, which is how the `/v1/chat/completions` route was found:
  this CrewAI version does not call Ollama's native `/api/chat` for an
  `ollama/...` model, it calls the OpenAI-compatible route. The proxy
  receipts all three routes (`/api/chat`, `/api/generate`,
  `/v1/chat/completions`); if your framework uses a different one, the
  calls still pass through, unreceipted, and the store tells you so by
  staying empty.
- Framework HTTP clients read proxy environment variables. This
  machine's `NO_PROXY` carried bracketed IPv6 entries (`[::1]`) that
  the installed httpx version cannot parse, and LLM construction
  failed with `Invalid port: ':1]'` before any call was made.
  Setting `NO_PROXY=127.0.0.1,localhost` (both cases) for the run
  fixed it. On any proxied network, localhost must be in `NO_PROXY`
  in a form your HTTP client accepts, or local model calls never
  leave the framework.

## Notes

- Receipts cover the model calls. CrewAI's own orchestration (task
  routing, memory, tool execution inside your process) is not a model
  call and gets no receipt; the inputs to each call, which include
  the task prompts and any tool results the framework feeds back, are
  committed in that call's receipt.
- The telemetry line in the code above keeps the run local. CrewAI
  telemetry is the framework's business; the receipts are yours.
