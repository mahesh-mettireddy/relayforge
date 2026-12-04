"""SDK assembly. Imported only when telemetry is configured and the `telemetry` extra is installed."""

from opentelemetry.exporter.otlp.proto.http.metric_exporter import OTLPMetricExporter
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.metrics.export import MetricExporter, PeriodicExportingMetricReader
from opentelemetry.sdk.metrics.view import View
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor, SpanExporter

from relayforge.infrastructure.telemetry.attributes import ALLOWED_METRIC_LABELS
from relayforge.infrastructure.telemetry.exporters import GuardedMetricExporter, GuardedSpanExporter
from relayforge.infrastructure.telemetry.status import DegradedTelemetry

EXPORT_TIMEOUT_S = 5  # a hung collector costs a background thread at most this long per batch


def build_providers(
    service_name: str,
    endpoint: str | None,
    state: DegradedTelemetry,
    *,
    span_exporter: SpanExporter | None = None,
    metric_exporter: MetricExporter | None = None,
    metric_interval_ms: int = 60_000,
) -> tuple[TracerProvider, MeterProvider]:
    base = (endpoint or "").rstrip("/")
    spans = span_exporter or OTLPSpanExporter(endpoint=f"{base}/v1/traces", timeout=EXPORT_TIMEOUT_S)
    metrics = metric_exporter or OTLPMetricExporter(endpoint=f"{base}/v1/metrics", timeout=EXPORT_TIMEOUT_S)
    resource = Resource.create({"service.name": service_name})
    tracer_provider = TracerProvider(resource=resource)
    # BatchSpanProcessor queues and exports on its own thread: span.end() never waits for the exporter.
    tracer_provider.add_span_processor(
        BatchSpanProcessor(GuardedSpanExporter(spans, state), export_timeout_millis=EXPORT_TIMEOUT_S * 1000)
    )
    reader = PeriodicExportingMetricReader(
        GuardedMetricExporter(metrics, state),
        export_interval_millis=metric_interval_ms,
        export_timeout_millis=EXPORT_TIMEOUT_S * 1000,
    )
    # OBS-10 and OBS-11: an unlisted label key never reaches a data point.
    views = [View(instrument_name="*", attribute_keys=set(ALLOWED_METRIC_LABELS))]
    meter_provider = MeterProvider(metric_readers=[reader], resource=resource, views=views)
    return tracer_provider, meter_provider
