"""Environment-driven observability for the Product Studio API and worker.

Agloom ships the observers and the OpenTelemetry providers; this module decides
which ones the application runs. Spans and metrics are exported over OTLP to the
shared OpenTelemetry Collector when `OTEL_EXPORTER_OTLP_ENDPOINT` is set. Next to
Agloom's `agloom.*` instruments, the procrastinate job queue is reported as
`autonomous_product_studio.jobs{status}` and
`autonomous_product_studio.queue.oldest_job_age`, so the shared Grafana
dashboard can chart runs, policy outcomes, loop decisions, and queue health.
"""

from __future__ import annotations

import logging
import os
import socket
import threading
from collections.abc import Sequence
from dataclasses import dataclass, field

import psycopg
from agloom import (
    LangfuseObserver,
    LoggingObserver,
    Observer,
    Telemetry,
    TelemetryConfig,
)
from opentelemetry.metrics import CallbackOptions, Meter, Observation
from opentelemetry.sdk.metrics.export import MetricReader

APPLICATION_ID = "autonomous-product-studio"
SERVICE_NAME = APPLICATION_ID
METER_NAME = "autonomous_product_studio"
JOBS_METRIC = f"{METER_NAME}.jobs"
OLDEST_JOB_AGE_METRIC = f"{METER_NAME}.queue.oldest_job_age"
_TRUE_VALUES = {"1", "true", "yes", "on"}
_LOGGER = logging.getLogger(__name__)


def observability_enabled() -> bool:
    return os.getenv("AGLOOM_OBSERVABILITY_ENABLED", "").casefold() in _TRUE_VALUES


def otlp_endpoint() -> str | None:
    return os.getenv("OTEL_EXPORTER_OTLP_ENDPOINT", "").strip() or None


def langfuse_configured() -> bool:
    public_key = os.getenv("LANGFUSE_PUBLIC_KEY")
    secret_key = os.getenv("LANGFUSE_SECRET_KEY")
    if bool(public_key) != bool(secret_key):
        raise RuntimeError(
            "LANGFUSE_PUBLIC_KEY and LANGFUSE_SECRET_KEY must be configured together"
        )
    return (
        bool(public_key)
        and os.getenv("AGLOOM_LANGFUSE_ENABLED", "true").casefold() in _TRUE_VALUES
    )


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
        otlp_insecure=os.getenv("OTEL_EXPORTER_OTLP_INSECURE", "").casefold()
        in _TRUE_VALUES,
        metric_readers=tuple(metric_readers),
    )


@dataclass(frozen=True)
class AppTelemetry:
    """The observers and OpenTelemetry providers owned by one process."""

    observers: tuple[Observer, ...] = ()
    telemetry: Telemetry | None = None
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
                _LOGGER.exception(
                    "observer %s failed to shut down", type(observer).__name__
                )
        if self.telemetry is not None:
            self.telemetry.shutdown()


def start_telemetry(
    component: str = "api",
    *,
    database_url: str | None = None,
    metric_readers: Sequence[MetricReader] = (),
) -> AppTelemetry:
    """Create the configured observers and OpenTelemetry providers.

    Returns no observers unless `AGLOOM_OBSERVABILITY_ENABLED` is true. Queue
    gauges are registered when `database_url` is given; Langfuse is added only
    when both Langfuse keys are configured.
    """
    if not observability_enabled():
        return AppTelemetry()
    use_langfuse = langfuse_configured()
    telemetry = Telemetry(telemetry_config(component, metric_readers=metric_readers))
    if database_url:
        JobQueueMetrics(database_url).register(
            telemetry.meter_provider.get_meter(METER_NAME)
        )
    observers: list[Observer] = [LoggingObserver(), telemetry.observer()]
    if use_langfuse:
        observers.append(
            LangfuseObserver(
                public_key=os.environ["LANGFUSE_PUBLIC_KEY"],
                secret_key=os.environ["LANGFUSE_SECRET_KEY"],
                base_url=os.getenv("LANGFUSE_BASE_URL", "http://127.0.0.1:3000"),
                event_metadata={"application_id": APPLICATION_ID},
            )
        )
    return AppTelemetry(observers=tuple(observers), telemetry=telemetry)


def observability_status() -> dict[str, object]:
    """Non-sensitive telemetry configuration for the health endpoint."""
    enabled = observability_enabled()
    return {
        "enabled": enabled,
        "otlp": enabled and otlp_endpoint() is not None,
        "langfuse": enabled and langfuse_configured(),
    }


class JobQueueMetrics:
    """Reports procrastinate queue depth and age whenever metrics are collected."""

    def __init__(self, database_url: str) -> None:
        self._database_url = database_url

    def register(self, meter: Meter) -> None:
        meter.create_observable_gauge(
            JOBS_METRIC,
            callbacks=[self.jobs],
            unit="{job}",
            description="Procrastinate jobs by status.",
        )
        meter.create_observable_gauge(
            OLDEST_JOB_AGE_METRIC,
            callbacks=[self.oldest_queued_job_age],
            unit="s",
            description="Age of the oldest job waiting in the queue.",
        )

    def jobs(self, options: CallbackOptions | None = None) -> list[Observation]:
        try:
            with psycopg.connect(self._database_url, connect_timeout=2) as db:
                rows = db.execute(
                    "SELECT status::text, count(*) FROM procrastinate_jobs GROUP BY status"
                ).fetchall()
        except psycopg.Error:
            _LOGGER.warning("job queue metrics are unavailable")
            return []
        return [Observation(float(count), {"status": status}) for status, count in rows]

    def oldest_queued_job_age(
        self, options: CallbackOptions | None = None
    ) -> list[Observation]:
        try:
            with psycopg.connect(self._database_url, connect_timeout=2) as db:
                age = db.execute(
                    """SELECT COALESCE(EXTRACT(EPOCH FROM
                              now() - min(COALESCE(j.scheduled_at, e.at))), 0)
                       FROM procrastinate_jobs j
                       JOIN procrastinate_events e
                         ON e.job_id = j.id AND e.type = 'deferred'
                       WHERE j.status = 'todo'
                         AND (j.scheduled_at IS NULL OR j.scheduled_at <= now())"""
                ).fetchone()
        except psycopg.Error:
            _LOGGER.warning("job queue metrics are unavailable")
            return []
        return [Observation(float(age[0]) if age else 0.0)]
