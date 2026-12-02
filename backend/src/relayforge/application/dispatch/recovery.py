"""Conditions for leaving reconcile-only mode (RF-B09, DEP-RB-03 restore steps 4 and 5, DEP-21, T25).

The mode is entered after a restore. While it is on, no write is claimed or sent and reconciliation and
verification reads continue. Leaving needs ALL of the following, evaluated here as a pure function over
facts that
the infrastructure reads from the database itself. The operator's report is evidence of the work, never the
source of the facts it claims:

1. The authorization has the exact scope of `reopen_gate.py` (`AUTHORIZATION_SCOPE`) and names the backup that
   put the mode on.
2. The authorizer is a different person from the operator who entered the mode (independent verification).
3. The authorization is not earlier than the entry and not in the future.
4. The supplied reconciliation report hashes to the authorized digest, is a JSON object with a non-empty
   `queries_run`, a list `unresolved_items` and the same `backup_id`.
5. The report's `revocation_epochs` equal the epochs read now, so a revocation after the report invalidates it
   (DEP-RB-03 4e).
6. No claim is without an outcome: every action that was DISPATCHING or claimed has been verified, or marked
   OUTCOME_UNKNOWN by reconciliation (REC-07).
7. Every OUTCOME_UNKNOWN action still holds a HELD or QUARANTINED reservation, so no write on its
   resource can run
   after the mode ends (DSP-12, REC-04).
8. Unknown outcomes that remain are acknowledged by the authorizer (INV-12, INV-13: never marked success or
   retried
   without evidence).
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Any

AUTHORIZATION_SCOPE = "reopen-admission-and-enable-write-and-model-dispatch"


@dataclass(frozen=True)
class RecoveryEvidence:
    """Facts read from the database in the leave transaction."""

    entered_at: datetime
    entered_by: str
    backup_id: str
    now: datetime
    unresolved_claims: int
    unknown_actions: int
    unknown_without_reservation: int
    revocation_epochs: Mapping[str, int]


@dataclass(frozen=True)
class RecoveryAuthorization:
    """Same fields as the authorization record of `scripts/ops/reopen_gate.py`."""

    scope: str
    backup_id: str
    reconciliation_report_sha256: str
    unresolved_items_acknowledged: bool
    authorized_by: str
    authorized_at: datetime


def _report_failures(report: bytes, backup_id: str) -> tuple[list[str], Mapping[str, Any]]:
    try:
        data = json.loads(report)
    except (ValueError, UnicodeDecodeError):
        return ["REPORT_NOT_JSON"], {}
    if not isinstance(data, dict):
        return ["REPORT_NOT_OBJECT"], {}
    failed: list[str] = []
    if not isinstance(data.get("queries_run"), list) or not data["queries_run"]:
        failed.append("REPORT_QUERIES_MISSING")
    if not isinstance(data.get("unresolved_items"), list):
        failed.append("REPORT_UNRESOLVED_ITEMS_MISSING")
    if data.get("backup_id") != backup_id:
        failed.append("REPORT_BACKUP_MISMATCH")
    return failed, data


def evaluate_leave_conditions(
    evidence: RecoveryEvidence, auth: RecoveryAuthorization, report: bytes
) -> list[str]:
    """Returns the codes of every condition that failed. An empty list means the mode may be left."""
    failed: list[str] = []
    if auth.scope != AUTHORIZATION_SCOPE:
        failed.append("SCOPE_MISMATCH")
    if auth.backup_id != evidence.backup_id:
        failed.append("BACKUP_MISMATCH")
    if not auth.authorized_by.strip():
        failed.append("AUTHORIZER_MISSING")
    elif auth.authorized_by.strip() == evidence.entered_by.strip():
        failed.append("AUTHORIZER_NOT_INDEPENDENT")
    if auth.authorized_at.tzinfo is None:
        failed.append("AUTHORIZED_AT_NAIVE")
    elif auth.authorized_at < evidence.entered_at:
        failed.append("AUTHORIZED_BEFORE_ENTRY")
    elif auth.authorized_at > evidence.now:
        failed.append("AUTHORIZED_IN_FUTURE")
    if hashlib.sha256(report).hexdigest() != auth.reconciliation_report_sha256:
        failed.append("REPORT_HASH_MISMATCH")
    report_failed, data = _report_failures(report, evidence.backup_id)
    failed.extend(report_failed)
    reported = data.get("revocation_epochs")
    expected = {k: int(v) for k, v in evidence.revocation_epochs.items()}
    if not isinstance(reported, dict) or {str(k): v for k, v in reported.items()} != expected:
        failed.append("REVOCATION_EPOCH_NOT_VERIFIED")
    if evidence.unresolved_claims > 0:
        failed.append("CLAIMS_WITHOUT_OUTCOME")
    if evidence.unknown_without_reservation > 0:
        failed.append("UNKNOWN_OUTCOME_NOT_HELD")
    if evidence.unknown_actions > 0 and not auth.unresolved_items_acknowledged:
        failed.append("UNRESOLVED_NOT_ACKNOWLEDGED")
    return failed
