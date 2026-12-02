"""Pure planning rules of the retention jobs (DATA-RET-01..05). No database access here.

A job is described by a target type and a criteria document. The criteria always carry an absolute
`before` timestamp, so a job that is retried or resumed after a crash purges exactly the same range.
Job IDs are derived from tenant, target and cutoff day, so scheduling twice is idempotent.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import NAMESPACE_URL, UUID, uuid5

MAX_ATTEMPTS = 5
BATCH_SIZE = 500
TERMINAL_RUN_STATUSES = ("COMPLETED", "FAILED", "DENIED", "CANCELLED", "EXPIRED")

_NS = uuid5(NAMESPACE_URL, "https://relayforge.invalid/retention")


class RetentionError(Exception):
    """A retention job cannot run. `code` is a safe, stable reason code (no row content)."""

    def __init__(self, code: str, detail: str = "") -> None:
        super().__init__(f"{code}: {detail}" if detail else code)
        self.code = code


@dataclass(frozen=True)
class Target:
    name: str
    retention_class: str
    # Settings key in workspace_settings.retention_days. None: the rule comes from the row (artifact TTL).
    days_key: str | None
    # True for jobs without a cutoff (erasure).
    erasure: bool = False


TARGETS: dict[str, Target] = {
    t.name: t
    for t in (
        Target("run_events", "ret:operational", "ret:operational"),
        Target("tenant_events", "ret:operational", "ret:operational"),
        Target("artifacts", "ret:artifact", None),
        Target("audit_events", "ret:audit", "ret:audit"),
        Target("artifacts_erasure", "ret:artifact", None, erasure=True),
    )
}


@dataclass(frozen=True)
class JobSpec:
    tenant_id: UUID
    job_id: UUID
    target_type: str
    retention_class: str
    criteria: dict[str, Any]


def job_id_for(tenant_id: UUID, target_type: str, token: str) -> UUID:
    return uuid5(_NS, f"job:{tenant_id}:{target_type}:{token}")


def event_id_for(job_id: UUID, name: str, attempt: int) -> UUID:
    """Deterministic audit event ID, so a retried step inserts its audit row once."""
    return uuid5(_NS, f"audit:{job_id}:{name}:{attempt}")


def day_cutoff(now: datetime, days: int) -> datetime:
    """Midnight UTC of the day `days` before `now`. Day granularity keeps job IDs stable within a day."""
    if now.tzinfo is None:
        raise RetentionError("NAIVE_CLOCK")
    if days < 1:
        raise RetentionError("INVALID_RETENTION_DAYS", "must be at least 1")
    moment = now.astimezone(UTC) - timedelta(days=days)
    return moment.replace(hour=0, minute=0, second=0, microsecond=0)


def parse_days(settings: Mapping[str, Any], key: str) -> int | None:
    """Retention days for a class, or None when not configured. Unset never means "purge everything"."""
    raw = settings.get(key)
    if raw is None:
        return None
    if isinstance(raw, bool) or not isinstance(raw, int) or raw < 1:
        raise RetentionError("INVALID_RETENTION_DAYS", key)
    return raw


def plan_scheduled_jobs(tenant_id: UUID, settings: Mapping[str, Any], now: datetime) -> list[JobSpec]:
    """Jobs one tenant needs at `now`. Expired artifacts are always eligible (per artifact TTL, DATA-RET-01).

    Event and audit purges run only for classes that have a configured duration.
    """
    specs: list[JobSpec] = []
    today = now.astimezone(UTC).replace(hour=0, minute=0, second=0, microsecond=0)
    for target in TARGETS.values():
        if target.erasure:
            continue
        if target.days_key is None:
            cutoff = today
        else:
            days = parse_days(settings, target.days_key)
            if days is None:
                continue
            cutoff = day_cutoff(now, days)
        specs.append(
            JobSpec(
                tenant_id=tenant_id,
                job_id=job_id_for(tenant_id, target.name, cutoff.date().isoformat()),
                target_type=target.name,
                retention_class=target.retention_class,
                criteria={"before": cutoff.isoformat()},
            )
        )
    return specs


def erasure_spec(tenant_id: UUID, export_id: UUID) -> JobSpec:
    """Erasure of every artifact blob of a tenant that is in DELETING state. Needs a READY export first."""
    target = TARGETS["artifacts_erasure"]
    return JobSpec(
        tenant_id=tenant_id,
        job_id=job_id_for(tenant_id, target.name, str(export_id)),
        target_type=target.name,
        retention_class=target.retention_class,
        criteria={"basis": "ERASURE", "export_id": str(export_id)},
    )


def validate_criteria(target_type: str, retention_class: str, criteria: Mapping[str, Any]) -> Target:
    """Reject jobs that would purge without a bound. Raises RetentionError with a safe code."""
    target = TARGETS.get(target_type)
    if target is None:
        raise RetentionError("UNKNOWN_TARGET", target_type)
    if target.retention_class != retention_class:
        raise RetentionError("CLASS_MISMATCH", target_type)
    if target.erasure:
        if criteria.get("basis") != "ERASURE":
            raise RetentionError("INVALID_CRITERIA", "erasure needs basis ERASURE")
        try:
            UUID(str(criteria.get("export_id")))
        except ValueError as exc:
            raise RetentionError("INVALID_CRITERIA", "erasure needs the export_id of a READY export") from exc
    else:
        parse_before(criteria)
    return target


def parse_before(criteria: Mapping[str, Any]) -> datetime:
    raw = criteria.get("before")
    if not isinstance(raw, str):
        raise RetentionError("INVALID_CRITERIA", "before is required")
    try:
        value = datetime.fromisoformat(raw)
    except ValueError as exc:
        raise RetentionError("INVALID_CRITERIA", "before is not an ISO timestamp") from exc
    if value.tzinfo is None:
        raise RetentionError("INVALID_CRITERIA", "before needs a time zone")
    return value
