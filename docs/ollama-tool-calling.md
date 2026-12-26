# Recipe: receipts for an Ollama agent with tool calling

**Status: run for real.** The code below ran in zambo-local's build
environment on 2026-12-26 against Ollama 0.13.5 and qwen2.5:0.5b. The
outcomes reported are the outcomes that happened, including the first
attempt's failure mode.

## The shape

An agent loop is just chat calls with a `tools` array. `ReceiptedOllama.chat`
accepts `tools` and puts them in the request payload, so the receipt's
input commitment covers the exact tool definitions the model was
offered, and the receipt for a tool-calling response commits to the
full returned message, `tool_calls` included. Every model call in the
loop gets its own receipt: the call that produced the tool call, and
the call that produced the final answer after the tool result went
back.

## The code

```python
import json
from zambo_local import ReceiptedOllama
from zambo_local.verify import verify_receipt

TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "get_weather",
            "description": "Get the current weather for a city",
            "parameters": {
                "type": "object",
                "properties": {
                    "city": {"type": "string", "description": "The city name"}
                },
                "required": ["city"],
            },
        },
    }
]


def get_weather(city: str) -> str:
    # Your tool runs locally, as always. This stand-in returns fixed
    # data so the example has no network dependency; replace the body
    # with your real tool.
    return json.dumps({"city": city, "conditions": "sunny", "temp_c": 27})


client = ReceiptedOllama()  # Ollama at http://127.0.0.1:11434
messages = [
    {
        "role": "system",
        "content": (
            "You are an agent with tools. You do not know the weather. "
            "Always call the get_weather tool first and answer only "
            "from its result."
        ),
    },
    {"role": "user", "content": "What is the weather in Tampa right now?"},
]

response, receipt = client.chat(
    "qwen2.5:0.5b", messages, options={"temperature": 0}, tools=TOOLS
)
print("receipt", receipt["id"], "verify:", verify_receipt(receipt).passed)

message = response["message"]
tool_calls = message.get("tool_calls") or []
if tool_calls:
    messages.append(message)
    for call in tool_calls:
        fn = call["function"]
        args = fn["arguments"]
        if isinstance(args, str):
            args = json.loads(args)
        result = get_weather(**args)  # the tool executes here, locally
        messages.append({"role": "tool", "content": result})
    response2, receipt2 = client.chat(
        "qwen2.5:0.5b", messages, options={"temperature": 0}, tools=TOOLS
    )
    print(response2["message"]["content"])
    print("receipt", receipt2["id"], "verify:", verify_receipt(receipt2).passed)
```

## What actually happened when this ran

With the system prompt above, the loop ran end to end:

- First call: the model returned an empty content with
  `tool_calls: [{"function": {"name": "get_weather", "arguments": {"city": "Tampa"}}}]`.
  Receipt `12336fb2-8779-458d-bc91-58da5cf0b0fb`, verify PASS.
- The tool executed locally, its JSON result went back as a `tool`
  message, and the second call answered "The current weather in Tampa
  is sunny with a temperature of 27°C.", matching the tool output.
  Receipt `25128428-e628-4fa7-a3a3-1acf1160a36f`, verify PASS.

And the honest contrast: the same loop run WITHOUT the system prompt
produced no tool call at all. The model answered directly from its own
weights ("The current weather in Tampa is sunny with a high of 75
degrees Fahrenheit."), a number no tool ever returned. That call is
receipted too (`e242bf61-0f39-4639-9bc2-04f0aa574fcc`, verify PASS),
and the receipt is exactly what lets anyone later prove the answer did
not come from the tool. Two lessons, both first-hand:

1. Small models skip tools unless the system prompt makes tool use the
   job. A 0.5B model is the weak end; larger tool-capable models
   behave better, but the pattern is the same.
2. The receipt does not make the model call the tool. It makes what
   the model actually did checkable afterwards, which is the point.

## Notes

- Tool results themselves are not model calls and get no receipt of
  their own; they enter the record as inputs to the next call, whose
  receipt commits to the full message list, tool result included.
- Ollama's tool calling is model-dependent. If the model returns no
  `tool_calls`, the loop above simply ends after the first receipted
  answer, which is the correct behavior: record what happened.
