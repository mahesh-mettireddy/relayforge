"""Telemetry setup without the SDK path: no-op when unconfigured, degraded signal when it cannot start (OBS-19)."""
import sys

import pytest

from relayforge.infrastructure.telemetry import setup_telemetry
from relayforge.infrastructure.telemetry.status import MISCONFIGURED, SDK_UNAVAILABLE


def test_not_configured_is_a_noop_and_not_degraded() -> None:
    t = setup_telemetry({})
    s = t.status()
    assert not t.enabled and not s.enabled and not s.degraded and s.reason is None
    with t.tracer_provider.get_tracer("x").start_as_current_span("s") as span:
        span.set_attribute("relayforge.run_id", "r")  # accepted and discarded
    t.meter_provider.get_meter("x").create_counter("c").add(1)
    t.shutdown()


def test_sdk_disabled_wins_over_an_endpoint() -> None:
    t = setup_telemetry({"OTEL_EXPORTER_OTLP_ENDPOINT": "http://127.0.0.1:4318", "OTEL_SDK_DISABLED": "true"})
    assert not t.enabled and not t.status().degraded


@pytest.mark.parametrize("endpoint", ["collector:4318", "file:///etc/passwd", "ftp://h"])
def test_a_non_http_endpoint_is_reported_degraded_not_raised(endpoint: str) -> None:
    t = setup_telemetry({"OTEL_EXPORTER_OTLP_ENDPOINT": endpoint})
    s = t.status()
    assert not t.enabled and s.degraded and s.reason == MISCONFIGURED


def test_missing_extra_is_reported_degraded_not_raised(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(sys.modules, "relayforge.infrastructure.telemetry.sdk", None)  # import fails
    t = setup_telemetry({"OTEL_EXPORTER_OTLP_ENDPOINT": "http://127.0.0.1:4318"})
    s = t.status()
    assert not t.enabled and s.degraded and s.reason == SDK_UNAVAILABLE and s.total_failures == 1
