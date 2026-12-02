"""Planning rules of the retention jobs. Pure functions, no database (TASK-46, DATA-RET-01..05)."""

import uuid
from datetime import UTC, datetime, timedelta, timezone

import pytest

from relayforge.infrastructure.retention.plan import (
    ERASURE_PURGED,
    ERASURE_RETAINED,
    EXTERNAL_LIMITS,
    TARGETS,
    RetentionError,
    day_cutoff,
    erasure_spec,
    event_id_for,
    job_id_for,
    parse_days,
    plan_scheduled_jobs,
    unset_retention_classes,
    validate_criteria,
)

TENANT = uuid.UUID("11111111-1111-4111-8111-111111111111")
NOW = datetime(2030, 6, 15, 12, 30, tzinfo=UTC)


def test_cutoff_is_midnight_utc_and_needs_a_zone():
    assert day_cutoff(NOW, 30) == datetime(2030, 5, 16, tzinfo=UTC)
    assert day_cutoff(NOW.astimezone(timezone(timedelta(hours=-11))), 30) == datetime(2030, 5, 16, tzinfo=UTC)
    with pytest.raises(RetentionError):
        day_cutoff(datetime(2030, 1, 1), 5)
    with pytest.raises(RetentionError):
        day_cutoff(NOW, 0)


@pytest.mark.parametrize("bad", [0, -1, "30", 1.5, True])
def test_invalid_days_are_rejected_not_treated_as_unset(bad):
    with pytest.raises(RetentionError) as err:
        parse_days({"ret:audit": bad}, "ret:audit")
    assert err.value.code == "INVALID_RETENTION_DAYS"


def test_unconfigured_class_never_schedules_a_purge():
    specs = plan_scheduled_jobs(TENANT, {}, NOW)
    assert [s.target_type for s in specs] == ["artifacts"], "only the per-artifact TTL applies without settings"


def test_configured_classes_schedule_their_targets_with_absolute_bounds():
    specs = plan_scheduled_jobs(TENANT, {"ret:operational": 30, "ret:audit": 365}, NOW)
    by_target = {s.target_type: s for s in specs}
    assert set(by_target) == {"run_events", "tenant_events", "outbox", "idempotency_keys", "artifacts", "audit_events"}
    assert by_target["run_events"].criteria == {"before": "2030-05-16T00:00:00+00:00"}
    assert by_target["audit_events"].criteria == {"before": "2029-06-15T00:00:00+00:00"}
    assert by_target["audit_events"].retention_class == "ret:audit"
    for s in specs:
        validate_criteria(s.target_type, s.retention_class, s.criteria)


def test_job_ids_are_stable_within_a_day_and_differ_across_tenants_and_days():
    a = plan_scheduled_jobs(TENANT, {"ret:operational": 30}, NOW)
    b = plan_scheduled_jobs(TENANT, {"ret:operational": 30}, NOW + timedelta(hours=3))
    c = plan_scheduled_jobs(TENANT, {"ret:operational": 30}, NOW + timedelta(days=1))
    d = plan_scheduled_jobs(uuid.uuid4(), {"ret:operational": 30}, NOW)
    assert [s.job_id for s in a] == [s.job_id for s in b]
    assert not {s.job_id for s in a} & {s.job_id for s in c}
    assert not {s.job_id for s in a} & {s.job_id for s in d}


def test_audit_event_ids_are_deterministic_per_step_and_attempt():
    job = job_id_for(TENANT, "run_events", "x")
    assert event_id_for(job, "started", 1) == event_id_for(job, "started", 1)
    assert event_id_for(job, "started", 1) != event_id_for(job, "started", 2)
    assert event_id_for(job, "failed", 1) != event_id_for(job, "started", 1)


@pytest.mark.parametrize(
    ("target", "cls", "criteria", "code"),
    [
        ("nope", "ret:audit", {"before": "2030-01-01T00:00:00+00:00"}, "UNKNOWN_TARGET"),
        ("run_events", "ret:audit", {"before": "2030-01-01T00:00:00+00:00"}, "CLASS_MISMATCH"),
        ("run_events", "ret:operational", {}, "INVALID_CRITERIA"),
        ("run_events", "ret:operational", {"before": "yesterday"}, "INVALID_CRITERIA"),
        ("run_events", "ret:operational", {"before": "2030-01-01T00:00:00"}, "INVALID_CRITERIA"),
        ("tenant_erasure", "ret:business", {}, "INVALID_CRITERIA"),
        ("tenant_erasure", "ret:business", {"basis": "ERASURE", "export_id": "x"}, "INVALID_CRITERIA"),
    ],
)
def test_criteria_without_a_bound_are_rejected(target, cls, criteria, code):
    with pytest.raises(RetentionError) as err:
        validate_criteria(target, cls, criteria)
    assert err.value.code == code


def test_erasure_spec_binds_the_export_and_is_idempotent():
    export = uuid.uuid4()
    spec = erasure_spec(TENANT, export)
    assert spec == erasure_spec(TENANT, export)
    assert spec.criteria == {"basis": "ERASURE", "export_id": str(export)}
    assert validate_criteria(spec.target_type, spec.retention_class, spec.criteria).erasure


def test_every_target_names_a_retention_class_of_the_data_model():
    classes = {"ret:operational", "ret:ephemeral", "ret:artifact", "ret:audit", "ret:business"}
    assert {t.retention_class for t in TARGETS.values()} <= classes


# ---------------------------------------------------------------- RF-B05 (B-12): unset is reported, never silent
def test_every_class_with_a_purge_target_and_no_duration_is_reported_as_unset():
    assert unset_retention_classes({}) == ["ret:audit", "ret:ephemeral", "ret:operational"]
    assert unset_retention_classes({"ret:operational": 30}) == ["ret:audit", "ret:ephemeral"]
    assert unset_retention_classes({"ret:operational": 30, "ret:audit": 90, "ret:ephemeral": 7}) == []


def test_an_invalid_duration_is_an_error_not_an_unset_class():
    with pytest.raises(RetentionError):
        unset_retention_classes({"ret:operational": 0})


def test_operational_and_ephemeral_tables_have_a_purge_target_per_class():
    by_class = {}
    for target in TARGETS.values():
        by_class.setdefault(target.retention_class, set()).add(target.name)
    assert {"outbox", "idempotency_keys", "run_events", "tenant_events"} <= by_class["ret:operational"]
    assert by_class["ret:ephemeral"] == {"sessions"}


def test_the_erasure_scope_names_every_table_once_and_every_external_store_has_a_reason():
    assert not set(ERASURE_PURGED) & set(ERASURE_RETAINED)
    assert all(reason.strip() for reason in ERASURE_RETAINED.values())
    assert {"temporal_history", "backups", "logs_and_telemetry", "context_summaries_caches_indexes"} <= set(EXTERNAL_LIMITS)
    assert all(reason.strip() for reason in EXTERNAL_LIMITS.values())
    assert "audit_events" in ERASURE_RETAINED and "approval_decisions" in ERASURE_RETAINED  # RET-06
    assert "audit_events" not in ERASURE_PURGED
