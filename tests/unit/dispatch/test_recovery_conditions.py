"""RF-B09 leave conditions as a pure function (no database)."""
import hashlib
import json
from datetime import UTC, datetime, timedelta

from relayforge.application.dispatch.recovery import (
    AUTHORIZATION_SCOPE,
    RecoveryAuthorization,
    RecoveryEvidence,
    evaluate_leave_conditions,
)

NOW = datetime(2030, 1, 1, 12, 0, tzinfo=UTC)
EVIDENCE = RecoveryEvidence(NOW - timedelta(hours=2), "op-a", "b1", NOW, 0, 0, 0, {"t1": 3})


def report(**over: object) -> bytes:
    return json.dumps({"queries_run": ["q"], "unresolved_items": [], "backup_id": "b1",
                       "revocation_epochs": {"t1": 3}} | over).encode()


def auth(rep: bytes, **over: object) -> RecoveryAuthorization:
    f: dict[str, object] = {"scope": AUTHORIZATION_SCOPE, "backup_id": "b1",
                            "reconciliation_report_sha256": hashlib.sha256(rep).hexdigest(),
                            "unresolved_items_acknowledged": True, "authorized_by": "op-b",
                            "authorized_at": NOW - timedelta(minutes=5)} | over
    return RecoveryAuthorization(**f)  # type: ignore[arg-type]


def test_all_conditions_met_returns_no_failures() -> None:
    rep = report()
    assert evaluate_leave_conditions(EVIDENCE, auth(rep), rep) == []


def test_every_failed_condition_is_listed() -> None:
    rep = report(queries_run=[], backup_id="zz", revocation_epochs={"t1": 2})
    bad = evaluate_leave_conditions(
        RecoveryEvidence(NOW - timedelta(hours=2), "op-a", "b1", NOW, 2, 1, 1, {"t1": 3}),
        auth(rep, authorized_by="op-a", scope="x", unresolved_items_acknowledged=False,
             authorized_at=NOW + timedelta(minutes=1)), rep)
    assert set(bad) >= {"SCOPE_MISMATCH", "AUTHORIZER_NOT_INDEPENDENT", "AUTHORIZED_IN_FUTURE", "REPORT_QUERIES_MISSING",
                        "REPORT_BACKUP_MISMATCH", "REVOCATION_EPOCH_NOT_VERIFIED", "CLAIMS_WITHOUT_OUTCOME",
                        "UNKNOWN_OUTCOME_NOT_HELD", "UNRESOLVED_NOT_ACKNOWLEDGED"}


def test_naive_authorization_time_is_refused() -> None:
    rep = report()
    assert "AUTHORIZED_AT_NAIVE" in evaluate_leave_conditions(EVIDENCE, auth(rep, authorized_at=datetime(2030, 1, 1)), rep)


def test_report_that_is_not_an_object_is_refused() -> None:
    for raw in (b"[]", b"not json", b"\xff"):
        assert evaluate_leave_conditions(EVIDENCE, auth(raw), raw)
