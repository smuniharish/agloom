# Installation

This page covers the supported Python versions, installing Agloom and a model
integration with pip or uv, the optional extras, and the credentials the
examples use.

## Requirements

- CPython 3.12, 3.13, or 3.14 on Linux, macOS, or Windows. CI tests all three
  Python versions on Linux.
- A LangChain chat model integration for your provider.

## Install the package

These instructions install the published package. This documentation also
covers unreleased 3.0.0 behavior. To try that version, clone
[the Agloom repository](https://github.com/smuniharish/agloom) and run
`uv sync --locked --all-extras --all-groups` from the checkout. Use
`uv run python` to run the examples in that environment.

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
| `langfuse` | `langfuse`, `agxai[langfuse]` | The [`LangfuseObserver`](../api/observability.md#agloom.LangfuseObserver) and exporting agxai explainability records to Langfuse |
| `postgres` | `agentbarrier[postgres-binary]`, `langgraph-checkpoint-postgres` | A PostgreSQL policy store and LangGraph checkpointer. Includes psycopg's bundled libpq, so no system PostgreSQL client library is needed. |
| `sqlite` | `langgraph-checkpoint-sqlite` | A durable SQLite LangGraph checkpointer for single-node deployments |

=== "pip"

    ```bash
    pip install "agloom[postgres]"
    pip install "agloom[sqlite,langfuse]"
    ```

=== "uv"

    ```bash
    uv add "agloom[postgres]"
    uv add "agloom[sqlite,langfuse]"
    ```

The agentbarrier SQLite policy store (`agentbarrier.runtime.SQLiteRuntimeStore`)
and LangGraph's in-memory checkpointer are available without extras. SQLite and
PostgreSQL are the validated storage backends for policy stores and
checkpointers.

## What comes with Agloom

Agloom builds on the LangChain 1.x and LangGraph 1.x runtimes and installs the
ecosystem packages it integrates with:

| Package | Role in Agloom |
|---|---|
| `langchain`, `langchain-core`, `langgraph` | Agents, middleware, graphs, checkpoints, interrupts, streaming |
| `pydantic` | Validated, immutable configuration and models |
| `agentbarrier` | Policy enforcement, approvals, idempotent consequential tools, audit receipts |
| `mcp-capability-router[langchain]` | MCP server registration, discovery, and invocation |
| `a2a-sdk[http-server]` | Serving agents over A2A and calling remote A2A agents |
| `behaviorweave` | Behavioral patterns and interventions, as LangChain middleware |
| `contextsage[langchain]` | Information-aware summarization, as LangChain middleware |
| `feedback-manager[langchain]` | Human and evaluator feedback for Loop Engineering |
| `refresh-engine` | Source refresh for Loop Engineering |
| `agxai[langgraph]` | Opt-in explainability: evidence, decisions, and per-audience explanations |
| `agskillmanager` | Agent skills injected by `SkillsMiddleware` |
| `sufficiency-engine`, `resourcera`, `parsefabric`, `retrievalloom` | `SufficiencyMiddleware`, `ResourceAdmissionMiddleware`, `ToolOutputParsingMiddleware`, and `RetrievalLoomCapabilityRouter` |
| `isolattice` | The sandboxed command tool, `sandbox_tool` |
| `xstructured` | Validated structured output |
| `opentelemetry-api`, `opentelemetry-sdk`, `opentelemetry-exporter-otlp-proto-grpc` | Native traces and metrics, exported over OTLP to a Collector, Prometheus, or any OTLP backend |
| `structlog` | Structured logs |

See [Ecosystem packages](../integrations/ecosystem.md) for how to use them.

## Model requirements

Any LangChain `BaseChatModel` works for DIRECT execution. Some features need
more from the model:

- **Tool calling** for tools and every tool-capable topology.
- **Structured output** (`with_structured_output`) for automatic execution
  selection, the Supervisor, Swarm, Planner, and Reflection decisions, and the
  [`ModelLoopEvaluator`](../api/loop.md#agloom.ModelLoopEvaluator). With a model
  that lacks it, pin a topology that needs no structured decisions, for example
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
