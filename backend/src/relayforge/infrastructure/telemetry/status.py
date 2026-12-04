"""Degraded-telemetry signal (OBS-19, ADR-08, TS-CH08).

A failing exporter or collector never blocks or fails business work. It flips this flag, which logs and any
operations or readiness view can read. The flag is information only: it is never an input to policy,
budgets or admission (OBS-15). Reason codes are a bounded set; no exception text is stored.
"""

import logging
import threading
from dataclasses import dataclass
from datetime import UTC, datetime

log = logging.getLogger("relayforge.telemetry")

EXPORT_FAILED = "EXPORT_FAILED"  # the exporter reported a failure result
EXPORT_ERROR = "EXPORT_ERROR"  # the exporter raised
SDK_UNAVAILABLE = "SDK_UNAVAILABLE"  # configured, but the `telemetry` extra is not installed
MISCONFIGURED = "MISCONFIGURED"  # the endpoint is not an http(s) URL


@dataclass(frozen=True)
class TelemetryStatus:
    enabled: bool
    degraded: bool
    reason: str | None
    consecutive_failures: int
    total_failures: int
    last_failure_at: datetime | None


class DegradedTelemetry:
    """Thread-safe state shared by the exporters (they run on SDK background threads)."""

    def __init__(self, *, enabled: bool = False) -> None:
        self._lock = threading.Lock()
        self._enabled = enabled
        self._reason: str | None = None
        self._consecutive = 0
        self._total = 0
        self._last: datetime | None = None

    def set_enabled(self, enabled: bool) -> None:
        with self._lock:
            self._enabled = enabled

    def record_failure(self, reason: str) -> None:
        with self._lock:
            was_degraded = self._reason is not None
            self._reason = reason
            self._consecutive += 1
            self._total += 1
            self._last = datetime.now(UTC)
        if not was_degraded:  # one log line per transition, not one per failed batch
            log.warning("telemetry degraded", extra={"reason": reason})

    def record_success(self) -> None:
        with self._lock:
            recovered = self._reason in (EXPORT_FAILED, EXPORT_ERROR)
            if recovered:
                self._reason = None
                self._consecutive = 0
        if recovered:
            log.info("telemetry recovered")

    def status(self) -> TelemetryStatus:
        with self._lock:
            return TelemetryStatus(
                enabled=self._enabled,
                degraded=self._reason is not None,
                reason=self._reason,
                consecutive_failures=self._consecutive,
                total_failures=self._total,
                last_failure_at=self._last,
            )
