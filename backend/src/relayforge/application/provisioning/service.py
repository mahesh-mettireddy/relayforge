"""Idempotent provisioning of a CI, dev or demo workspace member (SEC-06, SEC-27).

The service decides what may be provisioned (profile, issuer, role to grants). The repository applies it in
one tenant-scoped transaction and audits every created row.
"""
from collections.abc import Callable, Iterable, Mapping
from datetime import UTC, datetime, timedelta
from uuid import UUID

from relayforge.application.provisioning import guard
from relayforge.application.provisioning.errors import ProvisioningRefused
from relayforge.application.provisioning.model import SLUG, Identity, MemberPlan, MemberResult
from relayforge.application.provisioning.ports import DemoSteps, ProvisioningRepository
from relayforge.application.provisioning.roles import (
    MAX_SCOPED_TTL_MINUTES,
    ORDINARY_SEPARATED_FROM_SCOPED,
    SCOPED_RESOURCE_TABLE,
    SCOPED_ROLE_GRANTS,
    SCOPED_SEPARATED,
    SEPARATED_ROLES,
    grants_for,
    scoped_grants_for,
)

NOT_AVAILABLE = "NOT_AVAILABLE"
SCOPED_ROLES_KEYS = frozenset(SCOPED_ROLE_GRANTS)
DEFAULT_SCOPED_TTL_MINUTES = 60
DEFAULT_VALIDATION_WAIT_SECONDS = 240.0

NO_ENGINEER = (
    "no integration engineer was given, so no principal may register the connectors, create the versions and"
    " draft the contract (API-011, API-020)"
)


def unavailable(reason: str, **intended: object) -> dict[str, object]:
    return {"status": NOT_AVAILABLE, "reason": reason, **intended}


class ProvisioningService:
    def __init__(
        self,
        repository: ProvisioningRepository,
        *,
        profile: str,
        environ: Mapping[str, str],
        allowed_issuers: Iterable[str],
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        guard.require_profile(profile, environ)
        self._repository = repository
        self._profile = profile
        self._allowed = frozenset(allowed_issuers)
        self._clock = clock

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
            # An ordinary maker, checker or draft author can not also hold a scoped role (SEC-27).
            separated_from=SEPARATED_ROLES.get(role_key, frozenset())
            | (SCOPED_ROLES_KEYS if role_key in ORDINARY_SEPARATED_FROM_SCOPED else frozenset()),
        )
        return self._repository.ensure_member(plan)

    def ensure_scoped_member(
        self,
        *,
        workspace_slug: str,
        identity: Identity,
        role_key: str,
        resource_id: UUID,
        ttl_minutes: int,
    ) -> MemberResult:
        """A short-lived principal whose grants each name one resource (publisher, evaluator, activator)."""
        guard.require_issuer(identity.issuer, self._allowed)
        if not SLUG.match(workspace_slug):
            raise ProvisioningRefused("WORKSPACE_INVALID", "workspace slug must match ^[a-z0-9-]{3,63}$")
        grants = scoped_grants_for(role_key)
        if not 1 <= ttl_minutes <= MAX_SCOPED_TTL_MINUTES:
            raise ProvisioningRefused(
                "TTL_INVALID", f"a scoped identity lives 1 to {MAX_SCOPED_TTL_MINUTES} minutes"
            )
        plan = MemberPlan(
            profile=self._profile,
            workspace_slug=workspace_slug,
            workspace_name=f"Synthetic workspace {workspace_slug}",
            identity=identity,
            role_key=role_key,
            grants=grants,
            separated_from=SCOPED_SEPARATED[role_key],
            resource_id=resource_id,
            resource_table=SCOPED_RESOURCE_TABLE[role_key],
            expires_at=self._clock() + timedelta(minutes=ttl_minutes),
        )
        return self._repository.ensure_member(plan)

    def ensure_demo_workspace(
        self,
        *,
        workspace_slug: str,
        operator: Identity,
        reviewer: Identity,
        engineer: Identity | None = None,
        publisher: Identity | None = None,
        evaluator: Identity | None = None,
        activator: Identity | None = None,
        steps: DemoSteps | None = None,
        start_shadow_run: bool = False,
        validation_wait_seconds: float = DEFAULT_VALIDATION_WAIT_SECONDS,
    ) -> dict[str, object]:
        """Maker (operator) and checker (reviewer) are two distinct principals (SEC-27, SEC-75).

        With an `engineer` and `steps`, the workflow of the demo is prepared through the application commands
        as the principals that hold the permissions: the engineer registers and validates the connectors,
        binds their READ capabilities, creates the versions and drafts the deterministic contract. The
        resource-scoped `publisher` publishes it and the `activator` is bound to it. With `start_shadow_run`
        the operator admits one real shadow run (the worker executes it). Anything that cannot be done is
        reported as NOT_AVAILABLE
        with the reason, or DEFERRED when it waits for a resource that another workflow creates. Nothing is
        written with raw SQL on behalf of a step that has an application command."""
        given = [i for i in (operator, reviewer, engineer, publisher, evaluator, activator) if i is not None]
        if len({(i.issuer, i.subject) for i in given}) != len(given):
            raise ProvisioningRefused(
                "SEPARATION_OF_DUTIES",
                "operator, reviewer, engineer, publisher, evaluator and activator must differ",
            )
        if engineer is not None and steps is None:
            raise ProvisioningRefused("DEMO_STEPS_INVALID", "an engineer and the demo steps come together")
        maker = self.ensure_member(workspace_slug=workspace_slug, identity=operator, role_key="operator")
        checker = self.ensure_member(workspace_slug=workspace_slug, identity=reviewer, role_key="reviewer")
        out: dict[str, object] = {
            "workspace_id": str(maker.tenant_id),
            "operator": maker.to_json(),
            "reviewer": checker.to_json(),
        }
        report: dict[str, object] = {}
        out["steps"] = report
        if engineer is None or steps is None:
            for name in ("connector_instance", "connector_revision", "capabilities", "contract_draft"):
                report[name] = unavailable(NO_ENGINEER)
            report["contract_publish"] = unavailable(NO_ENGINEER)
            report["reconciliation_records"] = (
                unavailable("the shadow run needs a published contract, which needs an engineer")
                if start_shadow_run
                else {"status": "NOT_REQUESTED", "reason": "pass --start-shadow-run to admit the shadow run"}
            )
            self._unscoped_note(report, publisher, evaluator, activator)
            return out
        member = self.ensure_member(
            workspace_slug=workspace_slug, identity=engineer, role_key="integration_engineer"
        )
        out["engineer"] = member.to_json()
        prepared = steps.prepare(member.tenant_id, member.principal_id, wait_seconds=validation_wait_seconds)
        report.update(prepared.steps)
        revision = prepared.published_revision_id
        if prepared.contract_id is None:
            reason = "the contract draft is not available (see contract_draft)"
            report["contract_publish"] = unavailable(reason)
        elif publisher is None:
            report["contract_publish"] = (
                {"status": "PUBLISHED", "revision_id": str(revision)} if revision is not None
                else unavailable("no publisher identity was given (--publisher-dex-user-id)")
            )
        elif revision is not None:
            report["contract_publish"] = {"status": "PUBLISHED", "revision_id": str(revision)}
        elif prepared.draft_id is None:
            report["contract_publish"] = unavailable("the contract has no draft to publish")
        else:
            scoped = self.ensure_scoped_member(
                workspace_slug=workspace_slug, identity=publisher, role_key="publisher",
                resource_id=prepared.contract_id, ttl_minutes=DEFAULT_SCOPED_TTL_MINUTES,
            )
            out["publisher"] = scoped.to_json()
            revision = steps.publish(
                scoped.tenant_id, scoped.principal_id, prepared.contract_id, prepared.draft_id
            )
            report["contract_publish"] = {"status": "PUBLISHED", "revision_id": str(revision)}
        if prepared.contract_id is not None and activator is not None:
            bound = self.ensure_scoped_member(
                workspace_slug=workspace_slug, identity=activator, role_key="activator",
                resource_id=prepared.contract_id, ttl_minutes=DEFAULT_SCOPED_TTL_MINUTES,
            )
            out["activator"] = bound.to_json()
        if evaluator is not None:
            dataset = steps.eval_dataset(member.tenant_id) if prepared.contract_id is not None else None
            if dataset is None:
                report["evaluator"] = {
                    "status": "DEFERRED",
                    "reason": "an evaluator is bound to one evaluation dataset, and the evaluation workflow"
                    " has not created one yet. Run this command again afterwards",
                }
            else:
                bound_eval = self.ensure_scoped_member(
                    workspace_slug=workspace_slug, identity=evaluator, role_key="evaluator",
                    resource_id=dataset, ttl_minutes=DEFAULT_SCOPED_TTL_MINUTES,
                )
                out["evaluator"] = bound_eval.to_json()
        if not start_shadow_run:
            report["reconciliation_records"] = {
                "status": "NOT_REQUESTED", "reason": "pass --start-shadow-run to admit the shadow run",
            }
        elif revision is None:
            report["reconciliation_records"] = unavailable(
                "the shadow run needs a published contract revision (see contract_publish)"
            )
        else:
            run = steps.start_run(member.tenant_id, maker.principal_id, revision)
            report["reconciliation_records"] = dict(run)
            out["shadow_run_id"] = run["shadow_run_id"]
        return out

    @staticmethod
    def _unscoped_note(
        report: dict[str, object],
        publisher: Identity | None,
        evaluator: Identity | None,
        activator: Identity | None,
    ) -> None:
        for name, who in (("publisher", publisher), ("evaluator", evaluator), ("activator", activator)):
            if who is not None:
                report[name] = unavailable(
                    "a scoped role names a resource that only exists after the contract draft"
                )
