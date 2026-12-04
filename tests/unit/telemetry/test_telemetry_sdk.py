"""Telemetry with the SDK (extra `telemetry`): sanitizing, degraded signal, no blocking, FastAPI spans.

TS-CH08: the exporter fails, the business outcome does not change. ci-fast installs the extra and sets
RF_REQUIRE_TELEMETRY=1, so a missing extra fails there instead of skipping.
"""
import os
import threading
import time
from collections.abc import Sequence
from typing import Any

import pytest

if os.environ.get("RF_REQUIRE_TELEMETRY") == "1":
    import opentelemetry.sdk  # noqa: F401 - must import, no skip
else:
    pytest.importorskip("opentelemetry.sdk")
    pytest.importorskip("opentelemetry.exporter.otlp.proto.http")
    pytest.importorskip("opentelemetry.instrumentation.fastapi")

from fastapi import FastAPI
from fastapi.testclient import TestClient
from opentelemetry.sdk.metrics.export import MetricExporter, MetricExportResult, MetricsData
from opentelemetry.sdk.trace import ReadableSpan
from opentelemetry.sdk.trace.export import SpanExporter, SpanExportResult
from opentelemetry.trace import Status, StatusCode

from relayforge.infrastructure.telemetry import ALLOWED_SPAN_ATTRIBUTES, setup_telemetry
from relayforge.infrastructure.telemetry.instrumentation import instrument_fastapi
from relayforge.infrastructure.telemetry.status import EXPORT_ERROR, EXPORT_FAILED

PII_TEXT = "alice@example.com synthetic goal CONFIDENTIAL-MARKER"
RUN = "0f6c1c1e-6a39-4a4e-9a52-2d3c1a7a9a10"


class Capture(SpanExporter):
    def __init__(self) -> None:
        self.spans: list[ReadableSpan] = []

    def export(self, spans: Sequence[ReadableSpan]) -> SpanExportResult:
        self.spans.extend(spans)
        return SpanExportResult.SUCCESS


class Scripted(SpanExporter):
    def __init__(self, behaviour: str) -> None:
        self.behaviour = behaviour

    def export(self, spans: Sequence[ReadableSpan]) -> SpanExportResult:
        if self.behaviour == "raise":
            raise ConnectionError(PII_TEXT)
        if self.behaviour == "hang":
            time.sleep(3)
        return SpanExportResult.FAILURE if self.behaviour == "fail" else SpanExportResult.SUCCESS


class MetricCapture(MetricExporter):
    def __init__(self) -> None:
        super().__init__()
        self.data: list[MetricsData] = []

    def export(self, metrics_data: MetricsData, timeout_millis: float = 10_000, **kwargs: Any) -> MetricExportResult:
        self.data.append(metrics_data)
        return MetricExportResult.SUCCESS

    def force_flush(self, timeout_millis: float = 10_000) -> bool:
        return True

    def shutdown(self, timeout_millis: float = 30_000, **kwargs: Any) -> None:
        return None


def _business(t: Any) -> str:
    with t.tracer_provider.get_tracer("t").start_as_current_span("run.step") as span:
        span.set_attribute("relayforge.run_id", RUN)
        return "COMPLETED"


def test_exported_spans_carry_allowlisted_attributes_only() -> None:
    cap = Capture()
    t = setup_telemetry({}, span_exporter=cap)
    with t.tracer_provider.get_tracer("t").start_as_current_span("run.step") as span:
        span.set_attributes({"relayforge.run_id": RUN, "prompt": PII_TEXT, "relayforge.outcome": PII_TEXT,
                             "http.url": "https://h/v1/runs?token=s"})
        span.add_event("note", {"exception.message": PII_TEXT, "relayforge.status": "OK"})
        try:
            raise ValueError(PII_TEXT)
        except ValueError as exc:
            span.record_exception(exc)
            span.set_status(Status(StatusCode.ERROR, PII_TEXT))
    assert t.tracer_provider.force_flush(5000)
    assert len(cap.spans) == 1
    s = cap.spans[0]
    assert dict(s.attributes or {}) == {"relayforge.run_id": RUN}
    assert all(set(e.attributes or {}) <= ALLOWED_SPAN_ATTRIBUTES for e in s.events)
    assert s.status.description is None
    blob = repr((s.attributes, [(e.name, e.attributes) for e in s.events], s.status))
    assert "alice" not in blob and "CONFIDENTIAL" not in blob and "synthetic" not in blob
    assert not t.status().degraded
    t.shutdown()


@pytest.mark.parametrize(("behaviour", "reason"), [("raise", EXPORT_ERROR), ("fail", EXPORT_FAILED)])
def test_a_failing_exporter_sets_the_degraded_flag_and_the_business_outcome_is_unchanged(
    behaviour: str, reason: str
) -> None:
    exporter = Scripted(behaviour)
    t = setup_telemetry({}, span_exporter=exporter)
    assert _business(t) == "COMPLETED"
    t.tracer_provider.force_flush(5000)
    s = t.status()
    assert s.enabled and s.degraded and s.reason == reason and s.consecutive_failures >= 1
    assert s.last_failure_at is not None
    assert "alice" not in repr(s)  # no exception text in the signal
    exporter.behaviour = "ok"  # the collector comes back
    assert _business(t) == "COMPLETED"
    t.tracer_provider.force_flush(5000)
    assert not t.status().degraded and t.status().total_failures >= 1
    t.shutdown()


def test_a_hanging_exporter_never_blocks_the_business_thread() -> None:
    t = setup_telemetry({}, span_exporter=Scripted("hang"))
    started = time.monotonic()
    for _ in range(20):
        _business(t)
    assert time.monotonic() - started < 1.0  # export happens on the SDK thread
    threading.Thread(target=t.shutdown, daemon=True).start()


def test_an_unreachable_collector_is_degraded_and_does_not_fail_the_work() -> None:
    t = setup_telemetry({"OTEL_EXPORTER_OTLP_ENDPOINT": "http://127.0.0.1:9"})  # nothing listens on the discard port
    assert t.enabled
    started = time.monotonic()
    assert _business(t) == "COMPLETED"
    assert time.monotonic() - started < 1.0
    t.tracer_provider.force_flush(15000)
    assert t.status().degraded and t.status().reason in (EXPORT_ERROR, EXPORT_FAILED)
    t.shutdown()


def test_metric_labels_outside_the_allowlist_never_reach_a_data_point() -> None:
    cap = MetricCapture()
    t = setup_telemetry({}, metric_exporter=cap)
    counter = t.meter_provider.get_meter("m").create_counter("relayforge.runs")
    counter.add(1, {"status": "COMPLETED", "run_id": RUN, "tenant_id": "t-1", "error_message": PII_TEXT})
    t.meter_provider.force_flush(5000)
    points = [dp for md in cap.data for rm in md.resource_metrics for sm in rm.scope_metrics for m in sm.metrics
              for dp in m.data.data_points]
    assert points and all(dict(dp.attributes) == {"status": "COMPLETED"} for dp in points)
    t.shutdown()


def test_fastapi_spans_export_the_route_template_only() -> None:
    cap = Capture()
    t = setup_telemetry({}, span_exporter=cap)
    app = FastAPI()

    @app.get("/v1/runs/{run_id}")
    def get_run(run_id: str) -> dict[str, str]:
        return {"id": run_id}

    @app.get("/health/live")
    def live() -> dict[str, str]:
        return {"status": "ok"}

    assert instrument_fastapi(app, t)
    client = TestClient(app, headers={"Authorization": "Bearer SECRET-TOKEN"})
    assert client.get(f"/v1/runs/{RUN}?token=SECRET-QUERY").status_code == 200
    assert client.get("/health/live").status_code == 200
    t.tracer_provider.force_flush(5000)
    assert cap.spans
    for span in cap.spans:
        assert set(span.attributes or {}) <= ALLOWED_SPAN_ATTRIBUTES
        blob = repr((span.name, span.attributes))
        assert "SECRET" not in blob and "health" not in blob
    assert any((s.attributes or {}).get("http.route") == "/v1/runs/{run_id}" for s in cap.spans)
    t.shutdown()


def test_instrumentation_is_a_noop_for_a_noop_handle() -> None:
    assert instrument_fastapi(FastAPI(), setup_telemetry({})) is False
