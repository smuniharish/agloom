"""Environment-driven telemetry shared by every agent of one process.

Spans and metrics go through `agloom.Telemetry` and are exported over OTLP to
the shared OpenTelemetry Collector when `OTEL_EXPORTER_OTLP_ENDPOINT` is set.
Next to Agloom's `agloom.*` instruments, the lab records
`continuous_evidence_lab.runs{status}`, `continuous_evidence_lab.decisions{decision}`,
and the `continuous_evidence_lab.quality` gauge.
"""

from __future__ import annotations

import logging
import os
import socket
import threading
from collections.abc import Sequence
from dataclasses import dataclass, field

from opentelemetry.metrics import Meter, NoOpMeterProvider
from opentelemetry.sdk.metrics.export import MetricReader

from agloom import (
    LangfuseObserver,
    LoggingObserver,
    Observer,
    Telemetry,
    TelemetryConfig,
)

from .config import env_flag

APPLICATION_ID = "continuous-evidence-lab"
SERVICE_NAME = APPLICATION_ID
METER_NAME = "continuous_evidence_lab"

_LOGGER = logging.getLogger(__name__)


def observability_enabled() -> bool:
    return env_flag("OBSERVABILITY_ENABLED")


def otlp_endpoint() -> str | None:
    return os.getenv("OTEL_EXPORTER_OTLP_ENDPOINT", "").strip() or None


def _langfuse_keys() -> tuple[str | None, str | None]:
    public_key = os.getenv("LANGFUSE_PUBLIC_KEY") or None
    secret_key = os.getenv("LANGFUSE_SECRET_KEY") or None
    if bool(public_key) != bool(secret_key):
        raise RuntimeError(
            "LANGFUSE_PUBLIC_KEY and LANGFUSE_SECRET_KEY must be configured together"
        )
    return public_key, secret_key


def telemetry_config(
    component: str, *, metric_readers: Sequence[MetricReader] = ()
) -> TelemetryConfig:
    """The OpenTelemetry configuration of one process (`api` or `worker`)."""
    return TelemetryConfig(
        service_name=os.getenv("OTEL_SERVICE_NAME", "").strip() or SERVICE_NAME,
        resource_attributes={
            "service.instance.id": f"{socket.gethostname()}/{component}"
        },
        otlp_endpoint=otlp_endpoint(),
        otlp_insecure=env_flag("OTEL_EXPORTER_OTLP_INSECURE"),
        metric_readers=tuple(metric_readers),
    )


class LabMetrics:
    """The lab's own instruments; every attribute value is a bounded status."""

    def __init__(self, meter: Meter) -> None:
        self.runs = meter.create_counter(
            f"{METER_NAME}.runs",
            unit="{run}",
            description="Evidence runs by outcome.",
        )
        self.decisions = meter.create_counter(
            f"{METER_NAME}.decisions",
            unit="{decision}",
            description="Reviewer decisions.",
        )
        self.quality = meter.create_gauge(
            f"{METER_NAME}.quality",
            unit="1",
            description="Latest validated evidence quality.",
        )


def _noop_metrics() -> LabMetrics:
    return LabMetrics(NoOpMeterProvider().get_meter(METER_NAME))


@dataclass(frozen=True)
class AppTelemetry:
    """Logging, OpenTelemetry, and optional Langfuse observers of one process."""

    observers: tuple[Observer, ...] = ()
    telemetry: Telemetry | None = None
    metrics: LabMetrics = field(default_factory=_noop_metrics)
    _closed: threading.Event = field(
        default_factory=threading.Event, init=False, repr=False, compare=False
    )

    def shutdown(self) -> None:
        """Flush and stop observers in reverse order, then the providers.

        One failing observer never blocks the others; later calls do nothing.
        """
        if self._closed.is_set():
            return
        self._closed.set()
        for observer in reversed(self.observers):
            try:
                observer.flush()
                observer.shutdown()
            except Exception:
                _LOGGER.exception("telemetry shutdown failed")
        if self.telemetry is not None:
            self.telemetry.shutdown()


def start_telemetry(
    component: str, *, metric_readers: Sequence[MetricReader] = ()
) -> AppTelemetry:
    """Create the configured observers and OpenTelemetry providers.

    Returns no observers unless `OBSERVABILITY_ENABLED` is true; Langfuse is
    added only when both Langfuse keys are configured.
    """
    if not observability_enabled():
        return AppTelemetry()
    public_key, secret_key = _langfuse_keys()
    telemetry = Telemetry(telemetry_config(component, metric_readers=metric_readers))
    observers: list[Observer] = [LoggingObserver(), telemetry.observer()]
    if public_key and secret_key:
        observers.append(
            LangfuseObserver(
                public_key=public_key,
                secret_key=secret_key,
                base_url=os.getenv("LANGFUSE_BASE_URL", "http://127.0.0.1:3000"),
                event_metadata={
                    "application_id": APPLICATION_ID,
                    "component": component,
                },
            )
        )
    return AppTelemetry(
        observers=tuple(observers),
        telemetry=telemetry,
        metrics=LabMetrics(telemetry.meter_provider.get_meter(METER_NAME)),
    )


_PROCESS_TELEMETRY: AppTelemetry | None = None
_PROCESS_LOCK = threading.Lock()


def process_telemetry(component: str) -> AppTelemetry:
    """Return this process's telemetry, creating it on first use.

    An in-process worker shares the API's telemetry.
    """
    global _PROCESS_TELEMETRY
    with _PROCESS_LOCK:
        if _PROCESS_TELEMETRY is None:
            _PROCESS_TELEMETRY = start_telemetry(component)
        return _PROCESS_TELEMETRY


def observability_status() -> dict[str, object]:
    """Return the non-sensitive telemetry configuration."""
    enabled = observability_enabled()
    public_key = os.getenv("LANGFUSE_PUBLIC_KEY")
    secret_key = os.getenv("LANGFUSE_SECRET_KEY")
    return {
        "enabled": enabled,
        "otlp": enabled and otlp_endpoint() is not None,
        "langfuse": enabled and bool(public_key) and bool(secret_key),
    }
