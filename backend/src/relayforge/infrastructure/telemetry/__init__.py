"""OpenTelemetry integration (TASK-45, ADR-08, OBS-01, OBS-19, TS-CH08).

Telemetry is sampled and diagnostic. It is never authority, a queue or the audit record. Without
OTEL_EXPORTER_OTLP_ENDPOINT (or when OTEL_SDK_DISABLED=true) `setup_telemetry` returns a no-op handle.
When the exporter or collector fails, business work continues and `Telemetry.status()` reports `degraded`.

Optional dependencies live in the `telemetry` extra. This package imports only the OpenTelemetry API at module
level, so the API and the worker start without the extra.

Pinned (backend/pyproject.toml): opentelemetry-api, -sdk and -exporter-otlp-proto-http 1.45.3, and
opentelemetry-instrumentation-fastapi 0.66b3 (semantic conventions package 0.66b3, GenAI conventions are
development status at that version, so GenAI keys are limited to the allowlist in attributes.py).
"""

import logging
import os
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit

from opentelemetry.metrics import MeterProvider, NoOpMeterProvider
from opentelemetry.trace import NoOpTracerProvider, TracerProvider

from relayforge.infrastructure.telemetry.attributes import (
    ALLOWED_METRIC_LABELS,
    ALLOWED_SPAN_ATTRIBUTES,
    sanitize_attributes,
)
from relayforge.infrastructure.telemetry.status import (
    MISCONFIGURED,
    SDK_UNAVAILABLE,
    DegradedTelemetry,
    TelemetryStatus,
)

__all__ = [
    "ALLOWED_METRIC_LABELS",
    "ALLOWED_SPAN_ATTRIBUTES",
    "Telemetry",
    "TelemetryConfig",
    "TelemetryStatus",
    "sanitize_attributes",
    "setup_telemetry",
]

log = logging.getLogger("relayforge.telemetry")


@dataclass(frozen=True)
class TelemetryConfig:
    endpoint: str | None
    service_name: str
    disabled: bool

    @classmethod
    def from_env(cls, environ: Mapping[str, str]) -> "TelemetryConfig":
        endpoint = (environ.get("OTEL_EXPORTER_OTLP_ENDPOINT") or "").strip() or None
        return cls(
            endpoint=endpoint,
            service_name=environ.get("OTEL_SERVICE_NAME") or "relayforge",
            disabled=(environ.get("OTEL_SDK_DISABLED") or "").strip().lower() == "true",
        )


class Telemetry:
    """Providers plus the degraded signal. The providers are never installed globally."""

    def __init__(
        self,
        state: DegradedTelemetry,
        tracer_provider: TracerProvider,
        meter_provider: MeterProvider,
        enabled: bool,
    ) -> None:
        self._state = state
        self.tracer_provider = tracer_provider
        self.meter_provider = meter_provider
        self.enabled = enabled

    def status(self) -> TelemetryStatus:
        return self._state.status()

    def report_degraded(self, reason: str) -> None:
        self._state.record_failure(reason)

    def shutdown(self) -> None:
        """Flush and stop the exporters. Bounded by the export timeout and never raises."""
        for provider in (self.tracer_provider, self.meter_provider):
            stop = getattr(provider, "shutdown", None)
            if stop is not None:
                try:
                    stop()
                except Exception as exc:  # noqa: BLE001 - shutdown must not fail the process exit
                    log.debug("telemetry shutdown raised %s", type(exc).__name__)


def _noop(state: DegradedTelemetry) -> Telemetry:
    return Telemetry(state, NoOpTracerProvider(), NoOpMeterProvider(), enabled=False)


def setup_telemetry(
    environ: Mapping[str, str] | None = None,
    *,
    span_exporter: Any = None,
    metric_exporter: Any = None,
    metric_interval_ms: int = 60_000,
) -> Telemetry:
    """Build the telemetry handle. Never raises and never blocks. The exporter arguments are for tests."""
    cfg = TelemetryConfig.from_env(os.environ if environ is None else environ)
    state = DegradedTelemetry()
    injected = span_exporter is not None or metric_exporter is not None
    if cfg.disabled or (cfg.endpoint is None and not injected):
        return _noop(state)
    if cfg.endpoint is not None and urlsplit(cfg.endpoint).scheme not in ("http", "https"):
        state.record_failure(MISCONFIGURED)
        return _noop(state)
    try:
        from relayforge.infrastructure.telemetry.sdk import build_providers
    except ImportError:
        state.record_failure(SDK_UNAVAILABLE)
        return _noop(state)
    try:
        tracer_provider, meter_provider = build_providers(
            cfg.service_name,
            cfg.endpoint,
            state,
            span_exporter=span_exporter,
            metric_exporter=metric_exporter,
            metric_interval_ms=metric_interval_ms,
        )
    except Exception as exc:  # noqa: BLE001 - a bad exporter option must not stop the service
        log.warning("telemetry setup failed: %s", type(exc).__name__)
        state.record_failure(MISCONFIGURED)
        return _noop(state)
    state.set_enabled(True)
    return Telemetry(state, tracer_provider, meter_provider, enabled=True)
