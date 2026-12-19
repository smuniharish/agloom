"""Application-owned OpenTelemetry SDK providers for Agloom telemetry."""

from __future__ import annotations

import logging
import threading
from collections.abc import Mapping
from types import TracebackType
from typing import Self

from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.metrics.export import MetricReader, PeriodicExportingMetricReader
from opentelemetry.sdk.resources import SERVICE_NAME, SERVICE_VERSION, Resource
from opentelemetry.sdk.trace import SpanProcessor, TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor
from opentelemetry.sdk.trace.sampling import ParentBased, TraceIdRatioBased
from pydantic import BaseModel, ConfigDict, Field, SecretStr, field_validator

from agloom.observability.opentelemetry import OpenTelemetryObserver

_LOGGER = logging.getLogger("agloom.observability")


class TelemetryConfig(BaseModel):
    """Configuration of application-owned OpenTelemetry SDK providers.

    Attributes:
        service_name: The ``service.name`` resource attribute.
        service_version: The optional ``service.version`` resource attribute.
        resource_attributes: Additional bounded resource attributes, such as
            ``deployment.environment``.
        otlp_endpoint: The OTLP gRPC endpoint of a Collector or backend, such as
            ``http://otel-collector:4317``. Without it, no exporter is created
            and only `metric_readers` and `span_processors` receive telemetry.
        otlp_insecure: Whether the OTLP connection is plaintext.
        otlp_headers: OTLP request headers, such as authentication tokens.
            Values are secrets and never appear in ``repr`` or serialization.
        export_interval_seconds: The metric export interval.
        export_timeout_seconds: The per-export timeout for metrics and spans.
        trace_sample_ratio: The ratio of root traces sampled; child spans
            follow their parent's sampling decision.
        metric_readers: Additional runtime metric readers, such as an
            in-memory reader in tests. Excluded from serialization.
        span_processors: Additional runtime span processors. Excluded from
            serialization.
    """

    model_config = ConfigDict(frozen=True, extra="forbid", arbitrary_types_allowed=True)

    service_name: str = Field(default="agloom", min_length=1)
    service_version: str | None = None
    resource_attributes: Mapping[str, str] = Field(default_factory=dict)
    otlp_endpoint: str | None = None
    otlp_insecure: bool = False
    otlp_headers: Mapping[str, SecretStr] = Field(default_factory=dict)
    export_interval_seconds: float = Field(default=10.0, gt=0, allow_inf_nan=False)
    export_timeout_seconds: float = Field(default=10.0, gt=0, allow_inf_nan=False)
    trace_sample_ratio: float = Field(default=1.0, ge=0, le=1, allow_inf_nan=False)
    metric_readers: tuple[MetricReader, ...] = Field(default=(), exclude=True)
    span_processors: tuple[SpanProcessor, ...] = Field(default=(), exclude=True)

    @field_validator("otlp_endpoint")
    @classmethod
    def _require_endpoint_text(cls, value: str | None) -> str | None:
        if value is not None and not value.strip():
            raise ValueError("otlp_endpoint must not be blank")
        return value


class Telemetry:
    """OpenTelemetry SDK tracer and meter providers owned by the application.

    The providers are never installed globally, so a host's own global
    providers are untouched; pass `observer()` to as many agents as needed.
    Exporter failures are logged by the OpenTelemetry SDK and never reach
    agent execution. Call `shutdown()`, or use the instance as a context
    manager, to flush and release exporters.

    Args:
        config: The telemetry configuration.
    """

    def __init__(self, config: TelemetryConfig) -> None:
        self.config = config
        attributes: dict[str, str] = {
            **config.resource_attributes,
            SERVICE_NAME: config.service_name,
        }
        if config.service_version is not None:
            attributes[SERVICE_VERSION] = config.service_version
        resource = Resource.create(attributes)
        timeout_ms = config.export_timeout_seconds * 1000
        readers = list(config.metric_readers)
        processors = list(config.span_processors)
        if config.otlp_endpoint is not None:
            # gRPC exporters load only when OTLP export is configured.
            from opentelemetry.exporter.otlp.proto.grpc.metric_exporter import (
                OTLPMetricExporter,
            )
            from opentelemetry.exporter.otlp.proto.grpc.trace_exporter import (
                OTLPSpanExporter,
            )

            headers = {
                key: value.get_secret_value()
                for key, value in config.otlp_headers.items()
            }
            readers.append(
                PeriodicExportingMetricReader(
                    OTLPMetricExporter(
                        endpoint=config.otlp_endpoint,
                        insecure=config.otlp_insecure,
                        headers=headers,
                        timeout=config.export_timeout_seconds,
                    ),
                    export_interval_millis=config.export_interval_seconds * 1000,
                    export_timeout_millis=timeout_ms,
                )
            )
            processors.append(
                BatchSpanProcessor(
                    OTLPSpanExporter(
                        endpoint=config.otlp_endpoint,
                        insecure=config.otlp_insecure,
                        headers=headers,
                        timeout=config.export_timeout_seconds,
                    ),
                    export_timeout_millis=timeout_ms,
                )
            )
        self.meter_provider = MeterProvider(resource=resource, metric_readers=readers)
        self.tracer_provider = TracerProvider(
            resource=resource,
            sampler=ParentBased(TraceIdRatioBased(config.trace_sample_ratio)),
        )
        for processor in processors:
            self.tracer_provider.add_span_processor(processor)
        self._lock = threading.Lock()
        self._closed = False

    def observer(self) -> OpenTelemetryObserver:
        """Return an observer that records through these providers."""
        return OpenTelemetryObserver(
            tracer_provider=self.tracer_provider, meter_provider=self.meter_provider
        )

    def force_flush(self) -> bool:
        """Try both providers, log failures, and return whether both succeeded."""
        timeout_ms = int(self.config.export_timeout_seconds * 1000)
        flushed = True
        for name, provider in (
            ("tracer", self.tracer_provider),
            ("meter", self.meter_provider),
        ):
            try:
                succeeded = provider.force_flush(timeout_ms)
            except Exception:
                _LOGGER.exception("telemetry %s provider failed to flush", name)
                flushed = False
            else:
                if not succeeded:
                    _LOGGER.warning(
                        "telemetry %s provider did not finish flushing", name
                    )
                    flushed = False
        return flushed

    def shutdown(self) -> None:
        """Shut down both providers once, even if either one fails.

        A provider exception is propagated after both attempts. If both
        providers raise, the exceptions are grouped in tracer, meter order.
        """
        with self._lock:
            if self._closed:
                return
            self._closed = True
        try:
            self.tracer_provider.shutdown()
        except Exception as tracer_error:
            try:
                self.meter_provider.shutdown()
            except Exception as meter_error:
                raise ExceptionGroup(
                    "telemetry providers failed to shut down",
                    [tracer_error, meter_error],
                ) from None
            raise
        self.meter_provider.shutdown()

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        self.shutdown()
