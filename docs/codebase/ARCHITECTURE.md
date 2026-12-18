# Runtime architecture

## Architectural style

Agloom composes in-process LangChain runnables and LangGraph graphs. The host
application owns its identity, model clients, checkpointer, policy store, and
deployment. An HTTP server and durable job queue are application concerns,
not requirements for invoking the library.

## System flow

![Agloom request lifecycle](../assets/diagrams/request-lifecycle-light.png#only-light)
![Agloom request lifecycle](../assets/diagrams/request-lifecycle-dark.png#only-dark)

The factory wires application-provided components into an agent. A fixed
topology skips model-based analysis; an unpinned request uses structured
analysis and strategy selection. In a checkpointed run, authorization precedes
use of the thread. The optional outer loop evaluates the result and decides
whether to stop, pause, or iterate within its budgets.

## Module responsibilities

The agent owns admission and result shaping. The compiler and topology
builders own graph structure. Capability routing limits what the model sees;
configured policy governs execution at the tool boundary. The loop owns
objective evaluation and transition decisions. Observers receive runtime
events without controlling the result.

## Reused patterns

Configuration models and the agent factory expose dependency injection.
Topology and strategy interfaces support replacement. LangChain middleware
wraps model and tool behavior; store and observer interfaces separate runtime
logic from deployment-specific persistence and telemetry.

## Operational boundaries

Cancellation is cooperative. Providers and blocking operations need their
own deadlines. Recovery across processes needs durable checkpoints and, for
consequential calls, durable policy state. Unknown external outcomes require
reconciliation rather than automatic retry. See [Architecture](../architecture/index.md)
for the public runtime contracts.

## Evidence

- `src/agloom/agent/factory.py`, `src/agloom/agent/agent.py`, `src/agloom/config.py`
- `diagrams/request-lifecycle.mmd`, `src/agloom/compiler/compiler.py`,
  `src/agloom/loop/runner.py`, `src/agloom/policy/_middleware.py`,
  `src/agloom/observability/base.py`
