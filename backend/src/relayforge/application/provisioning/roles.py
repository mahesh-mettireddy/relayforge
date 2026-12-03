"""Role keys and the explicit grants each one implies (SEC-06, SEC-11, SEC-27, API_CONTRACTS section 3).

SECURITY.md names the roles of H§1 and API_CONTRACTS section 3 names the permissions, but neither defines the
mapping. These sets are the least-privilege reading for synthetic dev, CI and demo workspaces. They are
explicit lists: no wildcard, no `membership:*`, `grant:*`, `workspace:write`, `ops:*`, `audit:export` or
`activation:publish`, so a provisioned identity can not widen its own authority. Each grant is tenant-wide for
its resource type (`resource_id` NULL), the shape `RunStore.has_permission` reads.
"""
from dataclasses import dataclass

from relayforge.application.provisioning.errors import ProvisioningRefused


@dataclass(frozen=True)
class GrantSpec:
    permission: str
    resource_type: str


def _grants(*permissions: str) -> tuple[GrantSpec, ...]:
    return tuple(GrantSpec(p, p.split(":", 1)[0]) for p in sorted(set(permissions)))


ROLE_GRANTS: dict[str, tuple[GrantSpec, ...]] = {
    # Maker: prepares and runs work, can not decide approvals.
    "operator": _grants(
        "identity:read", "run:read", "run:create", "run:steer", "run:cancel", "artifact:read",
        "artifact:write", "contract:read", "connector:read", "capability:read", "approval:read",
        "activation:read", "eval:read",
    ),
    # Checker: reads the evidence and decides approvals, can not create or steer runs.
    "reviewer": _grants(
        "identity:read", "run:read", "artifact:read", "contract:read", "connector:read", "capability:read",
        "approval:read", "approval:decide", "activation:read",
    ),
    "integration_engineer": _grants(
        "identity:read", "connector:read", "connector:write", "connector:validate", "capability:read",
        "contract:read", "contract:write", "profile:read", "policy:read", "privacy:read", "run:read",
        "eval:read",
    ),
    "auditor": _grants(
        "identity:read", "run:read", "audit:read", "approval:read", "activation:read", "connector:read",
        "contract:read",
    ),
}

# SEC-27: a principal may not be both maker and checker in one workspace.
SEPARATED_ROLES: dict[str, frozenset[str]] = {
    "operator": frozenset({"reviewer"}),
    "reviewer": frozenset({"operator"}),
}

FORBIDDEN_PERMISSIONS = frozenset({
    "membership:write", "grant:write", "workspace:write", "activation:publish", "activation:revoke",
    "connector:revoke", "audit:export", "ops:health_detail", "contract:publish", "approval:revoke",
})


def grants_for(role_key: str) -> tuple[GrantSpec, ...]:
    try:
        return ROLE_GRANTS[role_key]
    except KeyError:
        raise ProvisioningRefused("ROLE_UNKNOWN", f"role key is not one of {sorted(ROLE_GRANTS)}") from None
