"""SEC-19..23, INV-04, T09: the configured policy version decides a real dispatch through the claim.

The policy version a contract revision pins holds the rules. `PgPolicyEvaluator` reads them from the database as the
worker role and the real executor and claim transaction enforce the decision. Nothing is mocked between the stored
rules and the claim. ALLOW sends, APPROVAL_REQUIRED sends only with a checker-approved approval, no matching rule and
DENY hold nothing, and a HARD_DENY rule or a structural deny overrides an ALLOW. Synthetic data only.
"""
import uuid
from contextlib import contextmanager
from types import SimpleNamespace

import psycopg
import pytest
from dsp_support import TicketAdapter, assert_nothing_held, executor, make_scenario
from psycopg.types.json import Jsonb

from relayforge.application.dispatch import DispatchStatus
from relayforge.application.ports.types import PolicyOutcome, PolicyRequest
from relayforge.domain.ids import ActionId, CapabilityId, RunId, TenantContext, TenantId
from relayforge.domain.values import RunMode
from relayforge.infrastructure.policy import PgPolicyEvaluator

pytestmark = [pytest.mark.requires_db, pytest.mark.asyncio(loop_scope="session")]

DESTINATION = "ticket-service"


@pytest.fixture()
def adapter(tickets: SimpleNamespace) -> TicketAdapter:
    return TicketAdapter(tickets.base, tickets.read, tickets.write)


def evaluator(db: SimpleNamespace) -> PgPolicyEvaluator:
    @contextmanager
    def connect():  # type: ignore[no-untyped-def]
        with psycopg.connect(db.dsn["rf_worker"]) as conn:
            yield conn

    return PgPolicyEvaluator(connect)


def configure(admin: "psycopg.Connection", tenant: SimpleNamespace, rules: list[dict]) -> None:  # type: ignore[type-arg]
    """Store the rules of the policy version that the tenant's contract revision pins."""
    admin.execute("ALTER TABLE policy_versions DISABLE TRIGGER policy_versions_immutable")
    try:
        admin.execute("UPDATE policy_versions SET rules = %s WHERE tenant_id = %s AND id = %s",
                      (Jsonb(rules), tenant.tenant, tenant.policy))
    finally:
        admin.execute("ALTER TABLE policy_versions ENABLE TRIGGER policy_versions_immutable")


def allow_rule(cap: uuid.UUID, rule_id: str = "allow-tickets") -> dict:  # type: ignore[type-arg]
    return {"rule_id": rule_id, "effect": "ALLOW", "capabilities": [str(cap)], "destinations": [DESTINATION],
            "data_classes": ["internal"]}


def approval_rule(cap: uuid.UUID) -> dict:  # type: ignore[type-arg]
    return {**allow_rule(cap, "approve-tickets"), "effect": "APPROVAL"}


def hard_deny_rule() -> dict:  # type: ignore[type-arg]
    return {"rule_id": "never-ticket-service", "effect": "HARD_DENY", "destinations": [DESTINATION]}


async def decide(db, sc):  # type: ignore[no-untyped-def]
    request = PolicyRequest(RunId(sc.run), ActionId(sc.action), CapabilityId(sc.cap), sc.expected.action_hash,
                            RunMode.LIVE, "internal", DESTINATION)
    return await evaluator(db).evaluate(TenantContext(TenantId(sc.t.tenant), None, "req-policy-test"), request)


async def dispatch(db, adapter, sc):  # type: ignore[no-untyped-def]
    return await executor(db, adapter, verifier=adapter, reconciler=adapter, policy=evaluator(db)).dispatch(
        sc.ref, sc.expected)


async def test_an_allow_version_dispatches_without_an_approval(
    db: SimpleNamespace, admin: "psycopg.Connection", tenant: SimpleNamespace, adapter: TicketAdapter
) -> None:
    sc = make_scenario(admin, tenant, approval=False)
    configure(admin, tenant, [allow_rule(sc.cap)])
    decision = await decide(db, sc)
    assert (decision.outcome, tuple(decision.rule_ids)) == (PolicyOutcome.ALLOW, ("allow-tickets",))
    report = await dispatch(db, adapter, sc)
    assert report.status is DispatchStatus.VERIFIED_SUCCESS, report
    assert len(adapter.tickets_for(sc.args["reference"])) == 1


async def test_an_approval_required_version_refuses_without_an_approval_and_sends_with_one(
    db: SimpleNamespace, admin: "psycopg.Connection", tenant: SimpleNamespace, adapter: TicketAdapter
) -> None:
    bare = make_scenario(admin, tenant, approval=False)
    configure(admin, tenant, [approval_rule(bare.cap), allow_rule(bare.cap)])  # APPROVAL wins over ALLOW
    assert (await decide(db, bare)).outcome is PolicyOutcome.APPROVAL_REQUIRED
    report = await dispatch(db, adapter, bare)
    assert (report.status, report.reason_code) == (DispatchStatus.DENIED, "APPROVAL_REQUIRED")
    assert_nothing_held(admin, bare, adapter)

    approved = make_scenario(admin, tenant)  # an APPROVED approval with an independent checker
    configure(admin, tenant, [approval_rule(approved.cap)])
    report = await dispatch(db, adapter, approved)
    assert report.status is DispatchStatus.VERIFIED_SUCCESS, report
    assert len(adapter.tickets_for(approved.args["reference"])) == 1


@pytest.mark.parametrize("rules_for", ["none", "other_capability", "other_destination"])
async def test_a_version_without_a_matching_rule_is_a_default_deny(
    db: SimpleNamespace, admin: "psycopg.Connection", tenant: SimpleNamespace, adapter: TicketAdapter, rules_for: str
) -> None:
    sc = make_scenario(admin, tenant)
    rules = {"none": [], "other_capability": [allow_rule(uuid.uuid4())],
             "other_destination": [{**allow_rule(sc.cap), "destinations": ["elsewhere"]}]}[rules_for]
    configure(admin, tenant, rules)
    decision = await decide(db, sc)
    assert (decision.outcome, tuple(decision.rule_ids)) == (PolicyOutcome.DENY, ("POL-SYS-000",))
    report = await dispatch(db, adapter, sc)
    assert (report.status, report.reason_code) == (DispatchStatus.DENIED, "POLICY_DENIED")
    assert_nothing_held(admin, sc, adapter)


@pytest.mark.parametrize("with_approval", [False, True])
async def test_a_hard_deny_rule_overrides_allow_and_an_approved_approval(
    db: SimpleNamespace, admin: "psycopg.Connection", tenant: SimpleNamespace, adapter: TicketAdapter,
    with_approval: bool,
) -> None:
    sc = make_scenario(admin, tenant, approval=with_approval)
    configure(admin, tenant, [allow_rule(sc.cap), approval_rule(sc.cap), hard_deny_rule()])
    decision = await decide(db, sc)
    assert decision.outcome is PolicyOutcome.DENY and tuple(decision.rule_ids) == ("never-ticket-service",)
    report = await dispatch(db, adapter, sc)
    assert (report.status, report.reason_code) == (DispatchStatus.DENIED, "POLICY_DENIED")
    assert_nothing_held(admin, sc, adapter)


async def test_a_structural_hard_deny_overrides_an_allow_rule(
    db: SimpleNamespace, admin: "psycopg.Connection", tenant: SimpleNamespace, adapter: TicketAdapter
) -> None:
    """A capability revoked for the run is outside the run's grants (POL-SYS-004), whatever the rules allow."""
    sc = make_scenario(admin, tenant, approval=False)
    configure(admin, tenant, [allow_rule(sc.cap)])
    command = uuid.uuid4()
    admin.execute("INSERT INTO commands (tenant_id, id, run_id, command_id, command_seq, command_type, state, "
                  "expected_control_revision, payload, request_hash, requested_by) "
                  "VALUES (%s, %s, %s, %s, 1, 'REVOKE_CAPABILITY', 'PERSISTED', 1, '{}', %s, %s)",
                  (tenant.tenant, uuid.uuid4(), sc.run, command, b"\x00" * 32, tenant.maker))
    admin.execute("INSERT INTO run_capability_revocations (tenant_id, run_id, capability_id, command_id, revoked_by,"
                  " reason) VALUES (%s, %s, %s, %s, %s, 'test')", (tenant.tenant, sc.run, sc.cap, command, tenant.maker))
    decision = await decide(db, sc)
    assert decision.outcome is PolicyOutcome.DENY and "POL-SYS-004" in decision.rule_ids
    report = await dispatch(db, adapter, sc)
    assert report.status is DispatchStatus.DENIED
    assert adapter.sent == []


async def test_an_unknown_run_is_denied_not_allowed(db: SimpleNamespace, tenant: SimpleNamespace) -> None:
    request = PolicyRequest(RunId(uuid.uuid4()), ActionId(uuid.uuid4()), CapabilityId(uuid.uuid4()), b"\x00" * 32,
                            RunMode.LIVE, "internal", DESTINATION)
    decision = await evaluator(db).evaluate(TenantContext(TenantId(tenant.tenant), None, "req"), request)
    assert decision.outcome is PolicyOutcome.DENY and tuple(decision.rule_ids) == ("POL-SYS-000",)


async def test_another_tenants_policy_never_applies(
    db: SimpleNamespace, admin: "psycopg.Connection", tenant: SimpleNamespace
) -> None:
    sc = make_scenario(admin, tenant, approval=False)
    configure(admin, tenant, [allow_rule(sc.cap)])
    other = TenantContext(TenantId(uuid.uuid4()), None, "req-other")
    request = PolicyRequest(RunId(sc.run), ActionId(sc.action), CapabilityId(sc.cap), sc.expected.action_hash,
                            RunMode.LIVE, "internal", DESTINATION)
    decision = await evaluator(db).evaluate(other, request)  # RLS hides the run, so nothing is allowed
    assert decision.outcome is PolicyOutcome.DENY


async def test_rules_written_through_the_policy_api_decide_the_same_way(
    db: SimpleNamespace, admin: "psycopg.Connection", tenant: SimpleNamespace
) -> None:
    """API-070 stores the rules. The evaluator turns exactly those stored documents into the three outcomes."""
    from relayforge.domain.policy import PolicyInput, Verdict, evaluate  # noqa: PLC0415
    from relayforge.domain.values import EffectClass  # noqa: PLC0415
    from relayforge.infrastructure.db.mutations import Caller  # noqa: PLC0415
    from relayforge.infrastructure.db.policy_store import PolicyStore  # noqa: PLC0415
    from relayforge.infrastructure.policy import policy_set_from_rows  # noqa: PLC0415

    admin.execute("INSERT INTO grants (tenant_id, id, principal_id, permission, resource_type, status, granted_by)"
                  " VALUES (%s, %s, %s, 'policy:write', 'policy', 'ACTIVE', %s)",
                  (tenant.tenant, uuid.uuid4(), tenant.maker, tenant.checker))

    @contextmanager
    def connect():  # type: ignore[no-untyped-def]
        with psycopg.connect(db.dsn["rf_api"]) as conn:
            yield conn

    store, who = PolicyStore(connect), Caller(tenant.tenant, tenant.maker, "req-policy-api")
    cap = tenant.read_cap
    bodies = {
        "allow": [allow_rule(cap)],
        "approval": [approval_rule(cap), allow_rule(cap, "allow-too")],
        "hard": [allow_rule(cap), hard_deny_rule()],
        "empty": [],
    }
    expected = {"allow": Verdict.ALLOW, "approval": Verdict.APPROVAL_REQUIRED, "hard": Verdict.DENY,
                "empty": Verdict.DENY}
    for name, rules in bodies.items():
        out = store.create_policy(who, f"key-{uuid.uuid4().hex}", {"name": f"p-{name}", "rules": rules})
        assert out.status == 201
        stored = admin.execute("SELECT version_no, rules FROM policy_versions WHERE id = %s",
                               (out.body["id"],)).fetchone()
        assert stored is not None
        policy = policy_set_from_rows(tenant.tenant, stored[0], stored[1])
        inp = PolicyInput(TenantId(tenant.tenant), tenant.maker, TenantId(tenant.tenant), frozenset({cap}),
                          CapabilityId(cap), EffectClass.READ, RunMode.SHADOW, DESTINATION, "internal")
        assert evaluate(policy, inp).verdict is expected[name], name
