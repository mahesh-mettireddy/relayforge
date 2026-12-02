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
        Target("outbox", "ret:operational", "ret:operational"),
        Target("idempotency_keys", "ret:operational", "ret:operational"),
        Target("sessions", "ret:ephemeral", "ret:ephemeral"),
        Target("artifacts", "ret:artifact", None),
        Target("audit_events", "ret:audit", "ret:audit"),
        Target("tenant_erasure", "ret:business", None, erasure=True),
    )
}

# ------------------------------------------------------- erasure scope (DATA-RET-04, RET-05, RET-06, RET-12)
# The erasure job reports on exactly this manifest. A table is either purged by a step of the job, or
# retained with a reason. Nothing is silently skipped, and a test compares the manifest with the live tables.
# Order matters: children before the tables they reference.
ERASURE_STEPS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("outbox", ("outbox",)),
    ("sessions", ("sessions",)),
    ("idempotency_keys", ("idempotency_keys",)),
    ("commands", ("run_capability_revocations", "commands")),
    ("feedback", ("feedback",)),
    ("run_clarifications", ("run_clarifications",)),
    ("model_calls", ("model_calls",)),
    ("context_envelopes", ("context_envelopes",)),
    ("run_events", ("run_events",)),
    ("tenant_events", ("tenant_events",)),
    ("entities", ("entity_revisions", "entities")),
    ("artifacts", ("artifact_blobs",)),  # blob bytes go, the metadata row stays as DELETED (DATA-ART-05)
)
ERASURE_PURGED: tuple[str, ...] = tuple(t for _, tables in ERASURE_STEPS for t in tables)
# Retained tables whose free text the job minimises (a subset of ERASURE_RETAINED): table to column.
ERASURE_SCRUBBED: dict[str, str] = {"recovery_mode": "reason", "recovery_mode_events": "reason"}
SCRUB_MARKER = "[erased]"

_AUDIT = "Mandatory audit evidence (RET-06). Minimised to IDs and codes. Removed only by the audit purge."
_FK_DECISIONS = (
    "Referenced by approval_decisions (ret:audit), which RET-06 keeps. Needs a scrub design (open item)."
)
_IDENTITY = "Principal identifiers are the actor references of the retained audit rows. Kept with them."
_CONFIG = "Versioned configuration, no customer content. Kept while referenced, then per policy (ret:config)."
_EVIDENCE = (
    "Evaluation and activation evidence (ret:evidence). Reviewed and sanitised before storage (RET-17)."
)
_RUN = "Run, plan and budget records are referenced by retained approvals and audit. Goals stay (open item)."

_RECOVERY = (
    "Operational safety and audit record of restores (DEPLOYMENT DEP-RB-03 step 4, RET-06, DATA-RET-04). "
    "Kept through erasure: deleting it could lift a reconcile-only safeguard or hide who restored what. "
    "The free text `reason` of the tenant's rows is replaced by the marker '[erased]' (minimised to safe "
    "references). Operator identifiers and backup IDs stay as actor references of the audit trail. "
    "The platform row (no tenant) is never touched. Doc gap: no document names recovery_mode, so the "
    "conservative option was chosen (keep everything, redact free text only)."
)

ERASURE_RETAINED: dict[str, str] = {
    "recovery_mode": _RECOVERY,
    "recovery_mode_events": _RECOVERY,
    "tenants": "The tenant record, in DELETING state, proves that erasure ran. Removed separately.",
    "audit_events": _AUDIT,
    "approval_decisions": _AUDIT,
    "retention_jobs": "The record of this and every other purge.",
    "audit_exports": "Export metadata. The export artifact outlives the erasure it was made for.",
    "security_audit_events": "Platform audit without a tenant ID (DATA-T60).",
    "principals": _IDENTITY,
    "memberships": _IDENTITY,
    "grants": _IDENTITY,
    "workspace_settings": _IDENTITY,
    "approvals": _FK_DECISIONS,
    "action_proposals": _FK_DECISIONS + " Holds action arguments (RESTRICTED): NOT erased.",
    "action_intents": _FK_DECISIONS,
    "action_attempts": _FK_DECISIONS,
    "receipts": _FK_DECISIONS,
    "resource_reservations": _FK_DECISIONS,
    "reconciliations": _FK_DECISIONS,
    "reconcile_queue": "IDs and due times only.",
    "runs": _RUN,
    "plan_revisions": _RUN,
    "steps": _RUN,
    "step_dependencies": _RUN,
    "run_budgets": _RUN,
    "budget_reservations": _RUN,
    "transition_keys": "Immutable IDs and event keys, referenced by retained runs.",
    "artifacts": "Metadata row kept as DELETED once the blob is erased (DATA-ART-05). Held ones stay ACTIVE.",
    "tenant_storage_usage": "Counters only.",
    "connector_instances": _CONFIG,
    "connector_revisions": _CONFIG,
    "connector_health": _CONFIG,
    "capabilities": _CONFIG,
    "validation_reports": _CONFIG,
    "contracts": _CONFIG,
    "contract_revisions": _CONFIG,
    "contract_revision_capabilities": _CONFIG,
    "prompt_versions": _CONFIG,
    "model_profiles": _CONFIG,
    "policy_versions": _CONFIG,
    "privacy_versions": _CONFIG,
    "dependency_versions": _CONFIG,
    "invalidation_log": _CONFIG,
    "eval_datasets": _EVIDENCE,
    "eval_cases": _EVIDENCE,
    "eval_runs": _EVIDENCE,
    "eval_results": _EVIDENCE,
    "activations": _EVIDENCE,
    "activation_capabilities": _EVIDENCE,
}

# Stores the database job cannot reach. They are named in every erasure outcome, so it is never read as
# complete (RET-08, RET-11, RET-12, RET-16, CONTEXT_ENGINE section 11.2).
EXTERNAL_LIMITS: dict[str, str] = {
    "temporal_history": (
        "Workflow history and visibility hold IDs and codes only (RET-11). They expire with the namespace "
        "retention, or by the procedure in DATA_MODEL.md DATA-RET-06 (RET-12). Not deleted by this job."
    ),
    "backups": (
        "Erased data stays in backups until they expire (RET-08). A restore can bring it back until the "
        "erasure is re-run (RET-10, DEPLOYMENT DEP-RB-03)."
    ),
    "logs_and_telemetry": "Retention is an operational setting, content is never logged (RET-16).",
    "context_summaries_caches_indexes": (
        "The schema has no summary, cache or index table. Context envelopes (purged here) hold metadata. "
        "An external retrieval index or cache is not deployed in P0. One that is added must add a step to "
        "ERASURE_STEPS, or this outcome stays PARTIAL for it."
    ),
    "model_provider": "Provider-side retention follows the provider terms. Only sanitised content goes out.",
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


def unset_retention_classes(settings: Mapping[str, Any]) -> list[str]:
    """Retention classes with a scheduled purge target and no configured duration (RET-01). Reported by the
    caller, because a class that is silently kept forever is a defect."""
    keys = sorted({t.days_key for t in TARGETS.values() if t.days_key is not None and not t.erasure})
    return [k for k in keys if parse_days(settings, k) is None]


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
    """Erasure of the tenant content in ERASURE_STEPS, for a DELETING tenant. Needs a READY export."""
    target = TARGETS["tenant_erasure"]
    return JobSpec(
        tenant_id=tenant_id,
        job_id=job_id_for(tenant_id, target.name, str(export_id)),
        target_type=target.name,
        retention_class=target.retention_class,
        criteria={"basis": "ERASURE", "export_id": str(export_id)},
    )


def erasure_scope() -> dict[str, Any]:
    """Names only (an audit row is size-bounded). The reasons are in ERASURE_RETAINED and EXTERNAL_LIMITS."""
    return {
        "scope": "DATABASE_CONTENT",
        "purged": list(ERASURE_PURGED),
        "scrubbed": sorted(ERASURE_SCRUBBED),
        "retained": sorted(ERASURE_RETAINED),
        "external_not_covered": sorted(EXTERNAL_LIMITS),
    }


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
