"""Requests and results of the provisioning service. Results carry IDs and flags only."""
import re
from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from relayforge.application.provisioning.errors import ProvisioningRefused
from relayforge.application.provisioning.roles import GrantSpec
from relayforge.domain.ids import PrincipalId, TenantId

PROFILES = ("dev", "ci", "demo")
# Profiles that may mint the resource-scoped publisher, evaluator and activator (B2-06). The owner approved
# them for the disposable CI stack (docs/operations/OWNER_ACTIONS.md item 11). The local synthetic demo uses the
# same roles as an extension that still needs the owner's decision
# (docs/governance/demo-provisioning-decisions.md). `dev` mints none.
SCOPED_PROFILES = ("ci", "demo")
SLUG = re.compile(r"^[a-z0-9-]{3,63}$")  # tenants.slug CHECK
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")
PROVISIONER_ISSUER = "relayforge:provisioning"  # not an OIDC issuer, so no token can ever match it
PROVISIONER_SUBJECT = "provisioner"


@dataclass(frozen=True)
class Identity:
    """A verified identity is (issuer, subject). The email is informational and never matched."""

    issuer: str
    subject: str
    email: str | None = None

    def __post_init__(self) -> None:
        for name, value in (("issuer", self.issuer), ("subject", self.subject)):
            if not value or value != value.strip() or _CONTROL.search(value) or len(value) > 512:
                raise ProvisioningRefused("IDENTITY_INVALID", f"{name} is empty or malformed")
        if self.email is not None and (_CONTROL.search(self.email) or len(self.email) > 200):
            raise ProvisioningRefused("IDENTITY_INVALID", "email is malformed")


@dataclass(frozen=True)
class MemberPlan:
    """What the repository applies in one transaction."""

    profile: str
    workspace_slug: str
    workspace_name: str
    identity: Identity
    role_key: str
    grants: tuple[GrantSpec, ...]
    separated_from: frozenset[str]
    # Scoped roles only: the single resource every `scoped` grant names, its table, the grant expiry, and the
    # rule that the workspace must already exist (a scoped role never creates a workspace).
    resource_id: UUID | None = None
    resource_table: str | None = None
    expires_at: datetime | None = None


@dataclass(frozen=True)
class MemberResult:
    tenant_id: TenantId
    principal_id: PrincipalId
    membership_id: UUID
    grant_ids: tuple[UUID, ...]
    role_key: str
    tenant_created: bool
    principal_created: bool
    membership_created: bool
    grants_created: int
    resource_id: UUID | None = None
    expires_at: datetime | None = None

    def to_json(self) -> dict[str, object]:
        return {
            "workspace_id": str(self.tenant_id),
            "principal_id": str(self.principal_id),
            "membership_id": str(self.membership_id),
            "role_key": self.role_key,
            "grant_ids": [str(g) for g in self.grant_ids],
            **({"resource_id": str(self.resource_id)} if self.resource_id else {}),
            **({"expires_at": self.expires_at.isoformat()} if self.expires_at else {}),
            "created": {
                "workspace": self.tenant_created,
                "principal": self.principal_created,
                "membership": self.membership_created,
                "grants": self.grants_created,
            },
        }
