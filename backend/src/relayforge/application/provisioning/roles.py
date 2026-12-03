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
    scoped: bool = False  # True: bound to one named resource (`grants.resource_id`) and short-lived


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
    # Prepares the versions a contract names (profile, prompt, policy, privacy: API-030..054) and drafts it,
    # but never publishes it, decides approvals or creates runs.
    "integration_engineer": _grants(
        "identity:read", "connector:read", "connector:write", "connector:validate", "capability:read",
        "contract:read", "contract:write", "profile:read", "profile:write", "policy:read", "policy:write",
        "privacy:read", "privacy:write", "artifact:write", "artifact:read", "run:read", "eval:read",
    ),
    "auditor": _grants(
        "identity:read", "run:read", "audit:read", "approval:read", "activation:read", "connector:read",
        "contract:read",
    ),
}

# Resource-scoped, short-lived roles for the owner-approved disposable CI and demo lifecycle (OWNER_ACTIONS
# item 11). Each scoped grant names exactly one resource (`resource_id`) and every grant of the role expires.
# The role reaches only the operation whose store checks the grant against that resource:
# `contract:publish` is checked with the contract ID (ContractStore.publish), `eval:run` with the dataset ID
# (EvalApiStore.start) and `activation:publish` with the contract ID (ActivationApiStore.publish).
# The publisher gets no `contract:write`: the owner approval keeps the draft author in the
# integration_engineer role, so author and publisher differ. `identity:read` is tenant-wide because the
# session lookup reads it before any resource exists. It expires with the rest.
SCOPED_ROLE_GRANTS: dict[str, tuple[GrantSpec, ...]] = {
    "publisher": (
        GrantSpec("identity:read", "identity"),
        GrantSpec("contract:publish", "contract", scoped=True),
        GrantSpec("contract:read", "contract", scoped=True),
    ),
    "evaluator": (
        GrantSpec("identity:read", "identity"),
        GrantSpec("eval:run", "eval_dataset", scoped=True),
    ),
    "activator": (
        GrantSpec("identity:read", "identity"),
        GrantSpec("activation:publish", "contract", scoped=True),
    ),
}
# Which table holds the named resource of each scoped role.
SCOPED_RESOURCE_TABLE = {"publisher": "contracts", "evaluator": "eval_datasets", "activator": "contracts"}
# Publisher, evaluator and activator are three different principals, and none is maker, checker or the draft
# author (SEC-27, SEC-75, EVAL-06): evidence is produced and activated by different people.
_SCOPED = frozenset(SCOPED_ROLE_GRANTS)
ORDINARY_SEPARATED_FROM_SCOPED = frozenset({"operator", "reviewer", "integration_engineer"})
SCOPED_SEPARATED: dict[str, frozenset[str]] = {
    role: (_SCOPED - {role}) | ORDINARY_SEPARATED_FROM_SCOPED for role in _SCOPED
}
MAX_SCOPED_TTL_MINUTES = 480

# SEC-27: a principal may not be both maker and checker in one workspace.
SEPARATED_ROLES: dict[str, frozenset[str]] = {
    "operator": frozenset({"reviewer"}),
    "reviewer": frozenset({"operator"}),
}

FORBIDDEN_PERMISSIONS = frozenset({
    "membership:write", "grant:write", "workspace:write", "activation:publish", "activation:revoke",
    "connector:revoke", "audit:export", "ops:health_detail", "contract:publish", "approval:revoke",
})


def scoped_grants_for(role_key: str) -> tuple[GrantSpec, ...]:
    try:
        return SCOPED_ROLE_GRANTS[role_key]
    except KeyError:
        raise ProvisioningRefused(
            "ROLE_UNKNOWN", f"scoped role must be one of {sorted(SCOPED_ROLE_GRANTS)}"
        ) from None


def grants_for(role_key: str) -> tuple[GrantSpec, ...]:
    try:
        return ROLE_GRANTS[role_key]
    except KeyError:
        raise ProvisioningRefused("ROLE_UNKNOWN", f"role key is not one of {sorted(ROLE_GRANTS)}") from None
