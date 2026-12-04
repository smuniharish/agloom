"""Environment-driven telemetry for the knowledge assistant.

Telemetry is off unless `AGLOOM_OBSERVABILITY_ENABLED` is true. When it is on,
every Agloom event is logged with structlog and recorded as OpenTelemetry spans
and metrics. When `OTEL_EXPORTER_OTLP_ENDPOINT` is set (for example the shared
Collector at `http://otel-collector:4317`), they are exported over OTLP gRPC;
`OTEL_EXPORTER_OTLP_INSECURE=true` selects plaintext gRPC and
`OTEL_SERVICE_NAME` overrides the default service name. When both
`LANGFUSE_PUBLIC_KEY` and `LANGFUSE_SECRET_KEY` are set, runs are also traced
in Langfuse; the Langfuse SDK reads its keys and `LANGFUSE_BASE_URL` from the
environment, so no credential passes through this module.
"""

from __future__ import annotations

import os
import socket
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING

from agloom import (
    LangfuseObserver,
    LoggingObserver,
    Observer,
    Telemetry,
    TelemetryConfig,
)

if TYPE_CHECKING:
    from opentelemetry.sdk.metrics.export import MetricReader

SERVICE_NAME = "enterprise-knowledge-assistant"

_ENABLED = frozenset({"1", "true", "yes", "on"})


@dataclass(frozen=True)
class AppTelemetry:
    """The observers passed to the agent; empty when telemetry is disabled."""

    observers: tuple[Observer, ...] = ()
    telemetry: Telemetry | None = None

    def shutdown(self) -> None:
        """Release every observer in reverse order, then the OTel providers."""
        for observer in reversed(self.observers):
            observer.shutdown()
        self.shutdown_providers()

    def shutdown_providers(self) -> None:
        """Flush and release the OTel providers once the agent closed its observers."""
        if self.telemetry is not None:
            self.telemetry.shutdown()


def _flag(name: str) -> bool:
    return os.getenv(name, "").strip().casefold() in _ENABLED


def observability_enabled() -> bool:
    return _flag("AGLOOM_OBSERVABILITY_ENABLED")


def otlp_endpoint() -> str | None:
    return os.getenv("OTEL_EXPORTER_OTLP_ENDPOINT", "").strip() or None


def langfuse_configured() -> bool:
    public_key = bool(os.getenv("LANGFUSE_PUBLIC_KEY"))
    if public_key != bool(os.getenv("LANGFUSE_SECRET_KEY")):
        raise RuntimeError(
            "LANGFUSE_PUBLIC_KEY and LANGFUSE_SECRET_KEY must be configured together"
        )
    return public_key


def telemetry_config(
    *, component: str = "api", metric_readers: Sequence[MetricReader] = ()
) -> TelemetryConfig:
    """Build the OpenTelemetry configuration from the environment."""
    return TelemetryConfig(
        service_name=os.getenv("OTEL_SERVICE_NAME", "").strip() or SERVICE_NAME,
        resource_attributes={
            "service.instance.id": f"{socket.gethostname()}/{component}"
        },
        otlp_endpoint=otlp_endpoint(),
        otlp_insecure=_flag("OTEL_EXPORTER_OTLP_INSECURE"),
        metric_readers=tuple(metric_readers),
    )


def start_telemetry(
    *, metadata: Mapping[str, str], metric_readers: Sequence[MetricReader] = ()
) -> AppTelemetry:
    """Create the configured observers and OpenTelemetry providers."""
    if not observability_enabled():
        return AppTelemetry()
    langfuse = langfuse_configured()
    telemetry = Telemetry(telemetry_config(metric_readers=metric_readers))
    observers: list[Observer] = [LoggingObserver(), telemetry.observer()]
    if langfuse:
        observers.append(LangfuseObserver(event_metadata=metadata))
    return AppTelemetry(tuple(observers), telemetry)


def observability_status() -> dict[str, object]:
    """Describe the telemetry configuration without exposing credentials."""
    enabled = observability_enabled()
    return {
        "enabled": enabled,
        "otlp": enabled and otlp_endpoint() is not None,
        "langfuse": enabled
        and bool(os.getenv("LANGFUSE_PUBLIC_KEY"))
        and bool(os.getenv("LANGFUSE_SECRET_KEY")),
    }
