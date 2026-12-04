"""FastAPI request spans and HTTP metrics (OBS-07 API admission). Hook for the API composition root.

    telemetry = setup_telemetry()
    instrument_fastapi(app, telemetry)

Health probes are excluded. Raw URLs, query strings and headers recorded by the instrumentation are
removed by the exporter allowlist (attributes.py); only the route template, method and status code
are exported.
"""

from typing import Any

from relayforge.infrastructure.telemetry import Telemetry
from relayforge.infrastructure.telemetry.status import SDK_UNAVAILABLE

EXCLUDED_URLS = "health/live,health/ready"


def instrument_fastapi(app: Any, telemetry: Telemetry) -> bool:
    """Returns True when the app was instrumented. A no-op handle leaves the app untouched."""
    if not telemetry.enabled:
        return False
    try:
        from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
    except ImportError:
        telemetry.report_degraded(SDK_UNAVAILABLE)
        return False
    FastAPIInstrumentor.instrument_app(
        app,
        tracer_provider=telemetry.tracer_provider,
        meter_provider=telemetry.meter_provider,
        excluded_urls=EXCLUDED_URLS,
    )
    return True
