"""Observability: events to logs, metrics, plain callables, and Langfuse.

Every agent emits normalized events (`AgentEvent`, see `EventName`) to its
observers. `LoggingObserver` writes structured logs with structlog,
`Telemetry` owns OpenTelemetry SDK providers (never installed globally)
whose observer records execution, policy, loop, and worker metrics and spans,
exported over OTLP when `OTEL_EXPORTER_OTLP_ENDPOINT` is set (Prometheus scrapes
them through the OpenTelemetry Collector), and any plain callable receives
events too. `LangfuseObserver` also traces model and
tool calls; it is attached here when `LANGFUSE_BASE_URL`,
`LANGFUSE_PUBLIC_KEY`, and `LANGFUSE_SECRET_KEY` point at a reachable Langfuse
(see examples/observability for a local stack).

Run:
    uv run python examples/23_observability.py
"""

import os
from collections.abc import Callable

from _support import metric_points, real_model, verified_text
from opentelemetry.sdk.metrics.export import InMemoryMetricReader

from agloom import (
    AgentConfig,
    AgentEvent,
    EventName,
    LangfuseObserver,
    LoggingObserver,
    ObservabilityConfig,
    Observer,
    Telemetry,
    TelemetryConfig,
    TopologyConfig,
    create_agent,
)


def langfuse() -> LangfuseObserver | None:
    """Return a Langfuse observer when Langfuse is configured and reachable."""
    names = ("LANGFUSE_BASE_URL", "LANGFUSE_PUBLIC_KEY", "LANGFUSE_SECRET_KEY")
    if not all(os.environ.get(name) for name in names):
        return None
    observer = LangfuseObserver()
    try:
        reachable = observer.client.auth_check()
    except Exception as error:
        reachable = False
        print(f"Langfuse is configured but unreachable ({type(error).__name__}).")
    if not reachable:
        observer.shutdown()
        return None
    return observer


STOCK = {"SKU-778": 42, "SKU-901": 7}


def stock_level(sku: str) -> int:
    """Return the units in stock for a product."""
    return STOCK.get(sku, 0)


def main() -> None:
    reader = InMemoryMetricReader()
    telemetry = Telemetry(
        TelemetryConfig(
            service_name="agloom-example",
            otlp_endpoint=os.environ.get("OTEL_EXPORTER_OTLP_ENDPOINT"),
            otlp_insecure=True,
            metric_readers=(reader,),
        )
    )
    events: list[AgentEvent] = []
    observers: list[Observer | Callable[[AgentEvent], object]] = [
        LoggingObserver(),
        telemetry.observer(),
        events.append,
    ]
    if (tracing := langfuse()) is not None:
        observers.append(tracing)

    agent = create_agent(
        AgentConfig(
            model=real_model(),
            tools=[stock_level],
            topology=TopologyConfig(pattern="react"),
            observability=ObservabilityConfig(observers=observers),
        )
    )
    answer = agent.invoke("How many units of SKU-778 are in stock?")
    print(verified_text(answer, "42"))

    agent.close()
    executions = metric_points(reader, "agloom.executions")
    telemetry.shutdown()

    names = [event.name for event in events]
    assert names[0] == EventName.AGENT_CREATED, names
    assert names[-1] == EventName.EXECUTION_COMPLETED, names
    assert {"agloom.execution.status": "completed", "agloom.topology": "react"} in (
        executions
    ), executions
    print("Events:", ", ".join(names))
    print("Executions:", executions)
    print(f"Langfuse: {'traced' if tracing else 'off'}")


if __name__ == "__main__":
    main()
