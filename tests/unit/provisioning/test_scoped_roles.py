"""Scoped publisher, evaluator and activator plans (OWNER_ACTIONS item 11). No database."""
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from relayforge.application.provisioning.errors import ProvisioningRefused
from relayforge.application.provisioning.model import SCOPED_PROFILES, Identity, MemberPlan, MemberResult
from relayforge.application.provisioning.roles import (
    MAX_SCOPED_TTL_MINUTES,
    ROLE_GRANTS,
    SCOPED_ROLE_GRANTS,
    SCOPED_SEPARATED,
    scoped_grants_for,
)
from relayforge.application.provisioning.service import ProvisioningService
from relayforge.domain.ids import PrincipalId, TenantId

ISSUER = "http://localhost:8080/dex"
NOW = datetime(2026, 12, 3, 12, 0, tzinfo=UTC)
ALLOWED_SCOPED = {
    "publisher": {"identity:read", "contract:publish", "contract:read"},
    "evaluator": {"identity:read", "eval:run"},
    "activator": {"identity:read", "activation:publish"},
}


class Capture:
    def __init__(self) -> None:
        self.plans: list[MemberPlan] = []

    def ensure_member(self, plan: MemberPlan) -> MemberResult:
        self.plans.append(plan)
        return MemberResult(TenantId(uuid.uuid4()), PrincipalId(uuid.uuid4()), uuid.uuid4(), (), plan.role_key,
                            False, True, True, 0, plan.resource_id, plan.expires_at)


def service(repo: Capture) -> ProvisioningService:
    return ProvisioningService(repo, profile="ci", environ={"RELAYFORGE_PROVISIONING_PROFILE": "ci",
                                                           "RELAYFORGE_ENV": "ci"},
                               allowed_issuers=[ISSUER], clock=lambda: NOW)


def ident(name: str = "a") -> Identity:
    return Identity(ISSUER, f"subject-{name}")


@pytest.mark.parametrize("role", sorted(SCOPED_ROLE_GRANTS))
def test_scoped_grants_are_exact_and_bound_to_a_resource(role: str) -> None:
    grants = scoped_grants_for(role)
    assert {g.permission for g in grants} == ALLOWED_SCOPED[role]
    assert all(g.scoped for g in grants if g.permission != "identity:read")
    assert not any("*" in g.permission for g in grants)
    assert not {g.permission.split(":")[0] for g in grants} & {"grant", "membership", "workspace", "ops", "audit"}


def test_the_three_roles_share_no_authority_beyond_identity() -> None:
    sets = [ALLOWED_SCOPED[r] - {"identity:read"} for r in ALLOWED_SCOPED]
    assert not (sets[0] & sets[1] or sets[0] & sets[2] or sets[1] & sets[2])


def test_no_ordinary_role_holds_a_scoped_permission_or_is_scoped() -> None:
    scoped_permissions = {p for ps in ALLOWED_SCOPED.values() for p in ps} - {"identity:read", "contract:read"}
    for role, grants in ROLE_GRANTS.items():
        assert not {g.permission for g in grants} & scoped_permissions, role
        assert not any(g.scoped for g in grants), role
    assert set(ROLE_GRANTS) == {"operator", "reviewer", "integration_engineer", "auditor"}


def test_each_scoped_role_is_separated_from_the_others_and_from_ordinary_roles() -> None:
    for role, separated in SCOPED_SEPARATED.items():
        assert role not in separated
        assert separated >= {"operator", "reviewer", "integration_engineer"} | (set(SCOPED_SEPARATED) - {role})


def test_the_plan_names_the_resource_expiry_and_table() -> None:
    repo = Capture()
    resource = uuid.uuid4()
    service(repo).ensure_scoped_member(workspace_slug="ws-test", identity=ident(), role_key="evaluator",
                                       resource_id=resource, ttl_minutes=30)
    plan = repo.plans[0]
    assert (plan.resource_id, plan.resource_table, plan.expires_at) == (resource, "eval_datasets",
                                                                       NOW + timedelta(minutes=30))
    assert plan.separated_from == SCOPED_SEPARATED["evaluator"]


@pytest.mark.parametrize("ttl", [0, -5, MAX_SCOPED_TTL_MINUTES + 1])
def test_ttl_is_bounded(ttl: int) -> None:
    with pytest.raises(ProvisioningRefused) as err:
        service(Capture()).ensure_scoped_member(workspace_slug="ws-test", identity=ident(), role_key="publisher",
                                                resource_id=uuid.uuid4(), ttl_minutes=ttl)
    assert err.value.code == "TTL_INVALID"


@pytest.mark.parametrize("role", ["admin", "operator", "reviewer", "*", "ci-activator", ""])
def test_only_the_three_scoped_roles_are_accepted(role: str) -> None:
    repo = Capture()
    with pytest.raises(ProvisioningRefused) as err:
        service(repo).ensure_scoped_member(workspace_slug="ws-test", identity=ident(), role_key=role,
                                           resource_id=uuid.uuid4(), ttl_minutes=10)
    assert err.value.code == "ROLE_UNKNOWN" and not repo.plans


def test_ordinary_roles_gain_no_resource_or_expiry() -> None:
    repo = Capture()
    service(repo).ensure_member(workspace_slug="ws-test", identity=ident(), role_key="operator")
    plan = repo.plans[0]
    assert plan.resource_id is None and plan.expires_at is None and plan.resource_table is None
    assert plan.separated_from >= {"reviewer", "publisher", "evaluator", "activator"}


def service_for(repo: Capture, profile: str) -> ProvisioningService:
    return ProvisioningService(repo, profile=profile, environ={"RELAYFORGE_PROVISIONING_PROFILE": profile,
                                                              "RELAYFORGE_ENV": profile},
                               allowed_issuers=[ISSUER], clock=lambda: NOW)


def test_the_dev_profile_cannot_mint_a_scoped_role_for_any_workspace() -> None:
    """B2-06: scoped publisher, evaluator and activator exist only under the profiles the record names."""
    repo = Capture()
    for role in sorted(SCOPED_ROLE_GRANTS):
        with pytest.raises(ProvisioningRefused) as refused:
            service_for(repo, "dev").ensure_scoped_member(
                workspace_slug="any-workspace", identity=ident(role), role_key=role,
                resource_id=uuid.uuid4(), ttl_minutes=30)
        assert refused.value.code == "SCOPED_PROFILE_REFUSED"
    assert repo.plans == []


def test_the_dev_profile_writes_nothing_when_a_demo_workspace_asks_for_a_scoped_identity() -> None:
    repo = Capture()
    with pytest.raises(ProvisioningRefused) as refused:
        service_for(repo, "dev").ensure_demo_workspace(
            workspace_slug="dev-workspace", operator=ident("o"), reviewer=ident("r"), publisher=ident("p"))
    assert refused.value.code == "SCOPED_PROFILE_REFUSED" and repo.plans == []


@pytest.mark.parametrize("profile", SCOPED_PROFILES)
def test_the_profiles_the_record_names_can_mint_a_scoped_role(profile: str) -> None:
    repo = Capture()
    service_for(repo, profile).ensure_scoped_member(
        workspace_slug="named-workspace", identity=ident(), role_key="publisher",
        resource_id=uuid.uuid4(), ttl_minutes=30)
    assert [p.role_key for p in repo.plans] == ["publisher"]


def test_the_governance_records_name_every_profile_that_can_mint_scoped_roles() -> None:
    root = Path(__file__).resolve().parents[3]
    owner = (root / "docs" / "operations" / "OWNER_ACTIONS.md").read_text(encoding="utf-8")
    demo = (root / "docs" / "governance" / "demo-provisioning-decisions.md").read_text(encoding="utf-8")
    for profile in SCOPED_PROFILES:
        assert f"`{profile}`" in owner, profile
        assert f"`{profile}`" in demo, profile
    assert "`dev`" in owner and "mints no scoped role" in owner
