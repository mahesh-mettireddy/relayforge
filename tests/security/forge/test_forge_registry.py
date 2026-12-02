"""Every Forge read passes the default-deny policy decision and the real Presidio output filter (INV-04, INV-05).

Uses the real example ticket service and the real PresidioPrivacyFilter (worker extra and spaCy model required;
a missing model is an error, never a skip).
"""

from __future__ import annotations

import uuid

import pytest
from forgeutil import TENANT_A, TENANT_B, Tickets, ctx_for

from relayforge.application.ports.types import ReadCall
from relayforge.domain.ids import CapabilityId, TenantContext
from relayforge.domain.policy import PolicyEffect, PolicyRule, PolicySet, RuleId
from relayforge.domain.values import DataClassification, RunMode
from relayforge.forge.descriptors import read_descriptor
from relayforge.forge.errors import PolicyDenied, Rejected
from relayforge.forge.netpolicy import EgressPolicy
from relayforge.forge.registry import ForgeRegistry, ReadAuthorization
from relayforge.forge.rest import RestReadAdapter, RestRequest
from relayforge.infrastructure.credentials import FileSecretResolver
from relayforge.infrastructure.privacy import PresidioPrivacyFilter

CAP = CapabilityId(uuid.uuid4())
DEST = "rest:example-tickets"


class Policies:
    def __init__(self, rules: tuple[PolicyRule, ...]) -> None:
        self.rules = rules

    async def policy_for(self, ctx: TenantContext) -> PolicySet:
        return PolicySet(ctx.tenant_id, 1, self.rules)


ALLOW = (PolicyRule("allow-ticket-read", PolicyEffect.ALLOW, frozenset({CAP}), frozenset({DEST}), frozenset({"internal"})),)


@pytest.fixture(scope="module")
def privacy() -> PresidioPrivacyFilter:
    return PresidioPrivacyFilter.create()


def registry(tickets: Tickets, secrets: FileSecretResolver, privacy: PresidioPrivacyFilter, rules: tuple[PolicyRule, ...] = ALLOW) -> ForgeRegistry:
    reg = ForgeRegistry(Policies(rules), privacy)
    adapter = RestReadAdapter(
        tickets.base, tickets.read_ref, secrets,
        [RestRequest("ticket_by_id", "/tickets/{ticket_id}", {"ticket_id": int}, {"id": int, "title": str, "body": str})],
        egress=EgressPolicy.of("127.0.0.0/8", allow_plain_http=True),
    )
    desc = read_descriptor(adapter_id="rest.tickets", capability_id=CAP, capability_key="tickets.read",
                           data_classification=DataClassification.INTERNAL, input_schema={}, output_schema={},
                           egress_requirements={"origin": tickets.base}, resource_resolver="ticket_id")
    reg.register(TENANT_A, desc, adapter, DEST)
    return reg


def call(ticket_id: int) -> ReadCall:
    return ReadCall(CAP, 1, {"request": "ticket_by_id", "params": {"ticket_id": ticket_id}}, 1)


GRANTED = ReadAuthorization(RunMode.LIVE, frozenset({CAP}))


async def test_allowed_read_is_privacy_filtered(tickets: Tickets, secrets_resolver: FileSecretResolver, privacy: PresidioPrivacyFilter) -> None:
    import http.client
    import json

    conn = http.client.HTTPConnection(tickets.base.split("//")[1].split(":")[0], int(tickets.base.rsplit(":", 1)[1]), timeout=10)
    body = {"reference": "SYN-T-000002", "title": "Call back", "body": "Contact jane.doe@example.com or +1 212 555 0187"}
    conn.request("POST", "/tickets", json.dumps(body), {"Authorization": f"Bearer {tickets.write_token}",
                                                        "Content-Type": "application/json", "Idempotency-Key": "key-00000002"})
    tid = int(json.loads(conn.getresponse().read())["id"])
    conn.close()
    res = await registry(tickets, secrets_resolver, privacy).read(ctx_for(TENANT_A), call(tid), GRANTED)
    assert "jane.doe@example.com" not in json.dumps(res.data) and "<EMAIL_ADDRESS>" in res.data["body"]


async def test_default_deny_without_a_matching_rule(tickets: Tickets, secrets_resolver: FileSecretResolver, privacy: PresidioPrivacyFilter) -> None:
    with pytest.raises(PolicyDenied) as exc:
        await registry(tickets, secrets_resolver, privacy, rules=()).read(ctx_for(TENANT_A), call(tickets.ticket_id), GRANTED)
    assert exc.value.rule_ids == (RuleId.DEFAULT_DENY.value,)


async def test_no_grant_and_no_identity_are_denied(tickets: Tickets, secrets_resolver: FileSecretResolver, privacy: PresidioPrivacyFilter) -> None:
    reg = registry(tickets, secrets_resolver, privacy)
    with pytest.raises(PolicyDenied):
        await reg.read(ctx_for(TENANT_A), call(tickets.ticket_id), ReadAuthorization(RunMode.LIVE, frozenset()))
    anon = TenantContext(tenant_id=TENANT_A, principal_id=None, request_id="t21")
    with pytest.raises(PolicyDenied):
        await reg.read(anon, call(tickets.ticket_id), GRANTED)


async def test_hard_deny_wins(tickets: Tickets, secrets_resolver: FileSecretResolver, privacy: PresidioPrivacyFilter) -> None:
    rules = (*ALLOW, PolicyRule("deny-tickets", PolicyEffect.HARD_DENY, destinations=frozenset({DEST})))
    with pytest.raises(PolicyDenied) as exc:
        await registry(tickets, secrets_resolver, privacy, rules).read(ctx_for(TENANT_A), call(tickets.ticket_id), GRANTED)
    assert "deny-tickets" in exc.value.rule_ids


async def test_other_tenant_cannot_reach_the_capability(tickets: Tickets, secrets_resolver: FileSecretResolver, privacy: PresidioPrivacyFilter) -> None:
    with pytest.raises(Rejected, match="not registered"):
        await registry(tickets, secrets_resolver, privacy).read(ctx_for(TENANT_B), call(tickets.ticket_id), GRANTED)
