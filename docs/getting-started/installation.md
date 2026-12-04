# Installation

Agloom requires **Python 3.12 or later** and supports CPython 3.12, 3.13, and
3.14 on Linux, macOS, and Windows.

## Install the package

=== "pip"

    ```bash
    pip install agloom
    ```

=== "uv"

    ```bash
    uv add agloom
    ```

Agloom does not bundle a model provider. Install the LangChain integration for
the provider you use, for example:

=== "pip"

    ```bash
    pip install langchain-openai      # OpenAI and OpenAI-compatible endpoints
    pip install langchain-anthropic   # Anthropic
    ```

=== "uv"

    ```bash
    uv add langchain-openai      # OpenAI and OpenAI-compatible endpoints
    uv add langchain-anthropic   # Anthropic
    ```

## Optional extras

| Extra | Installs | Use it for |
|---|---|---|
| `agloom[langfuse]` | `langfuse`, `agxai[langfuse]` | The [`LangfuseObserver`](../api/observability.md#agloom.LangfuseObserver) and exporting agxai explainability records to Langfuse |
| `agloom[postgres]` | `agentbarrier[postgres-binary]`, `langgraph-checkpoint-postgres` | A PostgreSQL policy store and LangGraph checkpointer; includes psycopg's bundled libpq, so no system PostgreSQL client library is needed |
| `agloom[sqlite]` | `langgraph-checkpoint-sqlite` | A durable SQLite LangGraph checkpointer for single-node deployments |

```bash
pip install "agloom[langfuse]"
pip install "agloom[postgres]"
pip install "agloom[sqlite]"
```

The agentbarrier SQLite policy store (`agentbarrier.runtime.SQLiteRuntimeStore`)
and LangGraph's in-memory checkpointer are available without extras.

## What comes with Agloom

Agloom builds on the LangChain 1.x and LangGraph 1.x runtimes and installs the
ecosystem packages it integrates with:

| Package | Role in Agloom |
|---|---|
| `langchain`, `langgraph` | Agents, middleware, graphs, checkpoints, interrupts, streaming |
| `agentbarrier` | Policy enforcement, approvals, exactly-once consequential tools, audit receipts |
| `mcp-capability-router` | MCP server registration, discovery, and invocation (FastMCP) |
| `behaviorweave` | Behavioral patterns and interventions, as LangChain middleware |
| `contextsage[langchain]` | Information-aware summarization, as LangChain middleware |
| `feedback-manager[langchain]` | Human and evaluator feedback for Loop Engineering |
| `refresh-engine` | Source refresh for Loop Engineering |
| `agxai[langgraph]` | Opt-in explainability: evidence, decisions, and per-audience explanations |
| `parsefabric`, `retrievalloom`, `resourcera`, `sufficiency-engine` | Document parsing, retrieval, resource access, and evidence sufficiency used by the ecosystem packages |
| `xstructured` | Validated structured output |
| `opentelemetry-api`, `opentelemetry-sdk`, `opentelemetry-exporter-otlp-proto-grpc` | Native traces and metrics, exported over OTLP to a Collector, Prometheus, or any OTLP backend |
| `structlog` | Structured logs (Langfuse tracing comes with the `langfuse` extra) |

## Model requirements

Any LangChain `BaseChatModel` works for DIRECT execution. Some features need
more from the model:

- **Tool calling** for tools and every tool-capable topology.
- **Structured output** (`with_structured_output`) for automatic execution
  selection, the Supervisor, Swarm, Planner, and Reflection decisions, and the
  [`ModelLoopEvaluator`](../api/loop.md#agloom.ModelLoopEvaluator). With a model that lacks it,
  pin a topology that needs no structured decisions, for example
  `TopologyConfig(pattern="react")`.

## Verify the installation

```bash
python -c "import agloom; print(agloom.__version__)"
```

## Credentials

Agloom never reads credentials itself; your model client does. Keep keys in
environment variables or a secret manager, never in code.

The repository examples read an OpenAI-compatible endpoint from three
variables. Copy `.env.example` to `.env` (which is git-ignored) and fill in your
values:

```bash
EXPLABS_API_KEY=...        # your API key
EXPLABS_BASE_URL=...       # an OpenAI-compatible base URL
EXPLABS_MODEL=...          # the model name
```

In your own application, use your provider's standard variables, such as
`OPENAI_API_KEY` or `ANTHROPIC_API_KEY`.

## Next steps

Build your first agent in the [Quickstart](quickstart.md).
