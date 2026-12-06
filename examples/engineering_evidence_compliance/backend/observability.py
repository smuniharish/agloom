"""Application telemetry: structured logs, OpenTelemetry, and Langfuse traces.

Agloom ships the observers and the OpenTelemetry providers; this module decides
which ones the application uses. Both feature areas share one set of observers
and providers. Spans and metrics, including the application's own
`engineering_evidence_compliance.audits` counter, are exported over OTLP to an
OpenTelemetry Collector, which serves them to Prometheus.
"""

from __future__ import annotations

import os
import socket
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass

from opentelemetry.metrics import Counter, Meter, NoOpMeterProvider
from opentelemetry.sdk.metrics.export import MetricReader

from agloom import (
    AgentEvent,
    LangfuseObserver,
    LoggingObserver,
    Observer,
    Telemetry,
    TelemetryConfig,
)

from .settings import APPLICATION_ID, Settings

SERVICE_NAME = "engineering-evidence-compliance"
METER_NAME = "engineering_evidence_compliance"
AUDITS_METRIC = f"{METER_NAME}.audits"
COMPONENT = "api"

_TRUE = frozenset({"1", "true", "yes", "on"})
_FALSE = frozenset({"0", "false", "no", "off"})

EventObserver = Observer | Callable[[AgentEvent], object]


@dataclass(frozen=True)
class AppTelemetry:
    """The observers, OpenTelemetry providers, and metrics of the application."""

    observers: tuple[EventObserver, ...]
    telemetry: Telemetry | None
    audits: Counter
    langfuse: LangfuseObserver | None

    def status(self) -> dict[str, object]:
        """Return the non-sensitive telemetry configuration."""
        return {
            "enabled": self.telemetry is not None,
            "otlp": self.telemetry is not None
            and self.telemetry.config.otlp_endpoint is not None,
            "langfuse": self.langfuse is not None,
        }

    def close_providers(self) -> None:
        """Flush and shut down the OpenTelemetry providers; later calls do nothing."""
        if self.telemetry is not None:
            self.telemetry.shutdown()

    def shutdown(self) -> None:
        """Shut the observers down in reverse order, then the providers."""
        for observer in reversed(self.observers):
            if isinstance(observer, Observer):
                observer.shutdown()
        self.close_providers()


def start_telemetry(
    settings: Settings,
    environ: Mapping[str, str] | None = None,
    *,
    metric_readers: Sequence[MetricReader] = (),
) -> AppTelemetry:
    """Create the observers configured by `settings` and the environment.

    Nothing is observed unless `settings.observability_enabled`. When enabled,
    `OTEL_EXPORTER_OTLP_ENDPOINT` selects the Collector that receives spans and
    metrics (nothing is exported without it), `OTEL_EXPORTER_OTLP_INSECURE`
    selects plaintext gRPC (by default, for `http://` endpoints), and
    `OTEL_SERVICE_NAME` overrides the service name. Langfuse tracing is added
    when `LANGFUSE_PUBLIC_KEY` and `LANGFUSE_SECRET_KEY` are both set;
    `LANGFUSE_BASE_URL` selects the server.

    Raises:
        ValueError: If only one Langfuse key is configured or
            `OTEL_EXPORTER_OTLP_INSECURE` is not a boolean.
    """
    env = os.environ if environ is None else environ
    public_key = env.get("LANGFUSE_PUBLIC_KEY") or None
    secret_key = env.get("LANGFUSE_SECRET_KEY") or None
    if (public_key is None) != (secret_key is None):
        raise ValueError(
            "LANGFUSE_PUBLIC_KEY and LANGFUSE_SECRET_KEY must be configured together"
        )
    if not settings.observability_enabled:
        meter = NoOpMeterProvider().get_meter(METER_NAME)
        return AppTelemetry(
            observers=(), telemetry=None, audits=_audits(meter), langfuse=None
        )
    endpoint = env.get("OTEL_EXPORTER_OTLP_ENDPOINT", "").strip() or None
    telemetry = Telemetry(
        TelemetryConfig(
            service_name=env.get("OTEL_SERVICE_NAME", "").strip() or SERVICE_NAME,
            resource_attributes={
                "service.instance.id": f"{socket.gethostname()}/{COMPONENT}"
            },
            otlp_endpoint=endpoint,
            otlp_insecure=_insecure(env, endpoint),
            metric_readers=tuple(metric_readers),
        )
    )
    langfuse = (
        LangfuseObserver(
            public_key=public_key,
            secret_key=secret_key,
            base_url=env.get("LANGFUSE_BASE_URL", "http://127.0.0.1:3000"),
            event_metadata={"application_id": APPLICATION_ID},
        )
        if public_key and secret_key
        else None
    )
    observers: tuple[EventObserver, ...] = (
        LoggingObserver(),
        telemetry.observer(),
        *((langfuse,) if langfuse is not None else ()),
    )
    return AppTelemetry(
        observers=observers,
        telemetry=telemetry,
        audits=_audits(telemetry.meter_provider.get_meter(METER_NAME)),
        langfuse=langfuse,
    )


def _audits(meter: Meter) -> Counter:
    return meter.create_counter(
        AUDITS_METRIC, unit="{audit}", description="Completed compliance audits."
    )


def _insecure(env: Mapping[str, str], endpoint: str | None) -> bool:
    raw = env.get("OTEL_EXPORTER_OTLP_INSECURE", "").strip().casefold()
    if not raw:
        return endpoint is not None and endpoint.startswith("http://")
    if raw in _TRUE:
        return True
    if raw in _FALSE:
        return False
    raise ValueError("OTEL_EXPORTER_OTLP_INSECURE must be a boolean")
