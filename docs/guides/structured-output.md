# Structured output

This guide shows how to get a validated object from an agent, together with
the prose answer, whatever execution mode or topology runs the request.
`agent.with_structured_output` takes a `StructuredOutputConfig` and delegates
validation to [xstructured](https://pypi.org/project/xstructured/).

**Goal:** typed data your application can consume directly.

## Prerequisites

- An agent created with `create_agent(AgentConfig(...))`.
- A schema: a Pydantic model, a `TypeAdapter`, a type annotation, or named
  schemas. Provider-native structured output is not required.

## Define the schema and wrap the agent

```python
from pydantic import BaseModel
from xstructured import ParserRequest

from agloom import StructuredOutputConfig


class OrderReport(BaseModel):
    order_id: str
    status: str
    delivery_date: str | None = None


structured = agent.with_structured_output(
    StructuredOutputConfig(parser=ParserRequest(target=OrderReport))
)
result = structured.invoke("Report the status of order A-1002.")
print(result.structured)
```

```text
order_id='A-1002' status='in transit' delivery_date='8 October'
```

The runnable accepts the same inputs as the agent (text, a list of messages,
or a mapping with `messages`) and is itself a LangChain runnable, so use
`ainvoke` in async code and compose it in LCEL chains:

```python
from langchain_core.messages import HumanMessage

result = await structured.ainvoke([HumanMessage("Report the status of order A-1001.")])
```

## Read the result

`invoke` returns an `xstructured.XStructuredResult`:

| Attribute | Contains |
| --- | --- |
| `structured` | The validated object |
| `content` | The prose of the answer, without the structured block |
| `raw` | The agent's original answer message |
| `recovered`, `repaired`, `repair_attempts` | Whether conservative recovery or model repair was needed |
| `metadata` | Schema fingerprint, parse duration, and message metadata |

## Tune validation and repair

Set `config` or `envelope` on `ParserRequest` to tune validation. To let a
model repair answers that fail validation, set `StructuredOutputConfig.repair`:

```python
from xstructured import ParserRequest

from agloom import StructuredOutputConfig

structured = agent.with_structured_output(
    StructuredOutputConfig(parser=ParserRequest(target=OrderReport), repair=model)
)
```

By default the schema instructions are appended to the latest user message.
Pass `inject_instructions=False` to send the input unchanged and place the
runnable's `instructions` in your own prompt. See the xstructured
documentation for envelopes, multiple values, and streaming.

## How it behaves

- The agent runs as usual (execution selection, tools, policies, and Loop
  Engineering); the schema is validated against the final answer, so it works
  for every topology, including multi-agent ones.
- Answers that cannot be parsed, recovered, or repaired raise an
  `xstructured.XStructuredError` subclass (for example `ParseError` or
  `RepairError`) to the caller.
- Agloom's internal decisions use the model's native structured output
  independently; `with_structured_output` only shapes the answer your
  application consumes.

## Expected result

`result.structured` is an `OrderReport` instance, and `result.content` holds
the remaining prose of the answer.

??? example "examples/19_structured_output.py"

    ```python
    --8<-- "examples/19_structured_output.py"
    ```

## Related

- [Agent API](../api/agent.md#agloom.Agent): `with_structured_output`.
- [Configuration](../getting-started/configuration.md): models and system prompts.
