"""Exporter wrappers: sanitize, and never let a failing backend reach business code (ADR-08, OBS-19).

Needs the `telemetry` extra. Exporters run on the SDK's background threads,
so an exception or a failure result here only updates the degraded flag.
"""

import logging
from collections.abc import Sequence
from typing import Any

from opentelemetry.sdk.metrics.export import MetricExporter, MetricExportResult, MetricsData
from opentelemetry.sdk.trace import Event, ReadableSpan
from opentelemetry.sdk.trace.export import SpanExporter, SpanExportResult
from opentelemetry.trace import Link
from opentelemetry.trace.status import Status

from relayforge.infrastructure.telemetry.attributes import sanitize_attributes
from relayforge.infrastructure.telemetry.status import EXPORT_ERROR, EXPORT_FAILED, DegradedTelemetry

log = logging.getLogger("relayforge.telemetry")


def sanitize_span(span: ReadableSpan) -> ReadableSpan:
    """A copy of the span with allowlisted attributes only. Event attributes (exception message, stack trace),
    link attributes and the status description are cleaned the same way; the span name and timing are kept."""
    events = [
        Event(e.name, sanitize_attributes(e.attributes), e.timestamp) for e in span.events
    ]
    links = [Link(link.context, sanitize_attributes(link.attributes)) for link in span.links]
    return ReadableSpan(
        name=span.name,
        context=span.context,
        parent=span.parent,
        resource=span.resource,
        attributes=sanitize_attributes(span.attributes),
        events=events,
        links=links,
        kind=span.kind,
        status=Status(span.status.status_code),
        start_time=span.start_time,
        end_time=span.end_time,
        instrumentation_scope=span.instrumentation_scope,
    )


class GuardedSpanExporter(SpanExporter):
    def __init__(self, inner: SpanExporter, state: DegradedTelemetry) -> None:
        self._inner = inner
        self._state = state

    def export(self, spans: Sequence[ReadableSpan]) -> SpanExportResult:
        try:
            result = self._inner.export([sanitize_span(s) for s in spans])
        except Exception as exc:  # noqa: BLE001 - the backend may fail in any way; business work must not see it
            log.debug("span export raised %s", type(exc).__name__)
            self._state.record_failure(EXPORT_ERROR)
            return SpanExportResult.FAILURE
        if result is SpanExportResult.SUCCESS:
            self._state.record_success()
        else:
            self._state.record_failure(EXPORT_FAILED)
        return result

    def force_flush(self, timeout_millis: int = 30000) -> bool:
        try:
            return bool(self._inner.force_flush(timeout_millis))
        except Exception:  # noqa: BLE001
            return False

    def shutdown(self) -> None:
        try:
            self._inner.shutdown()
        except Exception as exc:  # noqa: BLE001
            log.debug("span exporter shutdown raised %s", type(exc).__name__)


class GuardedMetricExporter(MetricExporter):
    """Label keys are restricted by the SDK view (see sdk.py), so metrics need no copy here."""

    def __init__(self, inner: MetricExporter, state: DegradedTelemetry) -> None:
        super().__init__(
            preferred_temporality=getattr(inner, "_preferred_temporality", None),
            preferred_aggregation=getattr(inner, "_preferred_aggregation", None),
        )
        self._inner = inner
        self._state = state

    def export(
        self, metrics_data: MetricsData, timeout_millis: float = 10_000, **kwargs: Any
    ) -> MetricExportResult:
        try:
            result = self._inner.export(metrics_data, timeout_millis=timeout_millis, **kwargs)
        except Exception as exc:  # noqa: BLE001
            log.debug("metric export raised %s", type(exc).__name__)
            self._state.record_failure(EXPORT_ERROR)
            return MetricExportResult.FAILURE
        if result is MetricExportResult.SUCCESS:
            self._state.record_success()
        else:
            self._state.record_failure(EXPORT_FAILED)
        return result

    def force_flush(self, timeout_millis: float = 10_000) -> bool:
        try:
            return bool(self._inner.force_flush(timeout_millis))
        except Exception:  # noqa: BLE001
            return False

    def shutdown(self, timeout_millis: float = 30_000, **kwargs: Any) -> None:
        try:
            self._inner.shutdown(timeout_millis=timeout_millis, **kwargs)
        except Exception as exc:  # noqa: BLE001
            log.debug("metric exporter shutdown raised %s", type(exc).__name__)
