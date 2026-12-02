"""Idempotent provisioning of a CI, dev or demo workspace member (SEC-06, SEC-27).

The service decides what may be provisioned (profile, issuer, role to grants). The repository applies it in
one tenant-scoped transaction and audits every created row.
"""
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any

from relayforge.application.provisioning import guard
from relayforge.application.provisioning.errors import ProvisioningRefused
from relayforge.application.provisioning.model import SLUG, Identity, MemberPlan, MemberResult
from relayforge.application.provisioning.ports import ProvisioningRepository
from relayforge.application.provisioning.roles import SEPARATED_ROLES, grants_for

NOT_AVAILABLE = "NOT_AVAILABLE"


@dataclass(frozen=True)
class DemoStep:
    name: str
    reason: str
    intended: Mapping[str, Any]

    def to_json(self) -> dict[str, object]:
        return {"status": NOT_AVAILABLE, "reason": self.reason, **self.intended}


# No application service writes these yet (API-011 POST /v1/connectors, contract drafts and the
# reconciliation records are unimplemented). They are reported, never written with raw SQL.
DEMO_STEPS: tuple[DemoStep, ...] = (
    DemoStep(
        "connector_instance",
        "no application service registers connector instances yet (API-011 is not implemented)",
        {"source": "examples/financial-reconciliation", "name": "example-postgres", "protocol": "SQL"},
    ),
    DemoStep(
        "connector_revision",
        "no application service creates connector revisions yet (API-011 is not implemented)",
        {"read_secret_ref_names": ["example_pg_reader"], "write_secret_ref": None},
    ),
    DemoStep(
        "contract_draft",
        "no contract service exists yet (API contract endpoints are not implemented)",
        {"contract": "financial-reconciliation"},
    ),
    DemoStep(
        "reconciliation_records",
        "the synthetic ledger and settlement records live in example-postgres and need a connector",
        {"source": "examples/financial-reconciliation/data"},
    ),
)


class ProvisioningService:
    def __init__(
        self,
        repository: ProvisioningRepository,
        *,
        profile: str,
        environ: Mapping[str, str],
        allowed_issuers: Iterable[str],
    ) -> None:
        guard.require_profile(profile, environ)
        self._repository = repository
        self._profile = profile
        self._allowed = frozenset(allowed_issuers)

    def ensure_member(
        self, *, workspace_slug: str, identity: Identity, role_key: str, workspace_name: str | None = None
    ) -> MemberResult:
        guard.require_issuer(identity.issuer, self._allowed)
        if not SLUG.match(workspace_slug):
            raise ProvisioningRefused("WORKSPACE_INVALID", "workspace slug must match ^[a-z0-9-]{3,63}$")
        plan = MemberPlan(
            profile=self._profile,
            workspace_slug=workspace_slug,
            workspace_name=workspace_name or f"Synthetic workspace {workspace_slug}",
            identity=identity,
            role_key=role_key,
            grants=grants_for(role_key),
            separated_from=SEPARATED_ROLES.get(role_key, frozenset()),
        )
        return self._repository.ensure_member(plan)

    def ensure_demo_workspace(
        self, *, workspace_slug: str, operator: Identity, reviewer: Identity
    ) -> dict[str, object]:
        """Maker (operator) and checker (reviewer) are two distinct principals (SEC-27, SEC-75)."""
        if (operator.issuer, operator.subject) == (reviewer.issuer, reviewer.subject):
            raise ProvisioningRefused("SEPARATION_OF_DUTIES", "operator and reviewer must differ")
        maker = self.ensure_member(workspace_slug=workspace_slug, identity=operator, role_key="operator")
        checker = self.ensure_member(workspace_slug=workspace_slug, identity=reviewer, role_key="reviewer")
        return {
            "workspace_id": str(maker.tenant_id),
            "operator": maker.to_json(),
            "reviewer": checker.to_json(),
            "steps": {s.name: s.to_json() for s in DEMO_STEPS},
        }
