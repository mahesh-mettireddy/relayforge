"""Approval binding to the canonical action hash, without a database (T09, T10, TASK-32)."""

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest

from relayforge.domain.approval import Approval, ApprovalStatus
from relayforge.domain.errors import ApprovalStale, SelfApproval
from relayforge.domain.hashing import (
    ActionHashDocument,
    BoundResource,
    DependencyEntry,
    action_hash,
    dependency_vector_hash,
)
from relayforge.domain.ids import ActionId, ApprovalId, PrincipalId, TenantContext, TenantId
from relayforge.infrastructure.approvals.repository import NO_CURRENT_VECTOR

NOW = datetime(2030, 1, 1, tzinfo=UTC)
TENANT = TenantId(uuid4())
MAKER, REVIEWER = PrincipalId(uuid4()), PrincipalId(uuid4())
CTX = TenantContext(TENANT, REVIEWER, "req-unit")
DOC = ActionHashDocument(
    tenant_id=TENANT,
    run_id=uuid4(),
    capability_id=uuid4(),
    capability_version=1,
    connector_revision_id=uuid4(),
    connector_config_hash="cfg",
    adapter_fingerprint="fp",
    contract_revision_id=uuid4(),
    mode="live",
    effect_class="WRITE",
    risk_class="HIGH",
    destination="ticket-service",
    resource_key="invoice:1",
    expected_resource_revision="1",
    bound_resources=[BoundResource(uuid4(), 1)],
    arguments={"amount": "50000"},
)
DEP = dependency_vector_hash([DependencyEntry("POLICY", str(uuid4()), 1)], 1)


def _approval(doc: ActionHashDocument) -> Approval:
    return Approval.request(
        CTX, ApprovalId(uuid4()), ActionId(uuid4()), MAKER, action_hash(doc), DEP, NOW + timedelta(hours=1), NOW
    )


@pytest.mark.parametrize(
    "change",
    [
        {"arguments": {"amount": "50001"}},
        {"destination": "other"},
        {"resource_key": "invoice:2"},
        {"expected_resource_revision": "2"},
        {"risk_class": "LOW"},
        {"capability_version": 2},
        {"connector_config_hash": "cfg2"},
        {"bound_resources": [BoundResource(uuid4(), 1)]},
    ],
)
def test_any_material_change_yields_a_hash_the_approval_does_not_cover(change: dict[str, object]) -> None:
    approval = _approval(DOC)
    other = action_hash(replace(DOC, **change))  # type: ignore[arg-type]
    assert other != approval.action_hash
    with pytest.raises(ApprovalStale):
        approval.decide(
            CTX,
            reviewer=REVIEWER,
            approve=True,
            expected_revision=1,
            action_hash=other,
            now=NOW,
            current_dependency_hash=DEP,
        )


def test_the_exact_hash_is_approved_and_the_maker_is_not_a_valid_reviewer() -> None:
    approval = _approval(DOC)
    decided = approval.decide(
        CTX,
        reviewer=REVIEWER,
        approve=True,
        expected_revision=1,
        action_hash=approval.action_hash,
        now=NOW,
        current_dependency_hash=DEP,
    )
    assert decided.status is ApprovalStatus.APPROVED
    with pytest.raises(SelfApproval):
        approval.decide(
            replace(CTX, principal_id=MAKER),
            reviewer=MAKER,
            approve=True,
            expected_revision=1,
            action_hash=approval.action_hash,
            now=NOW,
            current_dependency_hash=DEP,
        )


def test_no_current_vector_sentinel_never_equals_a_real_vector_hash() -> None:
    assert NO_CURRENT_VECTOR != DEP and len(NO_CURRENT_VECTOR) == 32
    approval = _approval(DOC)
    assert approval.effective_status(NOW, NO_CURRENT_VECTOR) is ApprovalStatus.REVOKED
    assert approval.effective_status(NOW + timedelta(hours=2), DEP) is ApprovalStatus.EXPIRED
