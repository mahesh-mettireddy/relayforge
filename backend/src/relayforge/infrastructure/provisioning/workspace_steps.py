"""Demo workspace steps that run through the supported application commands.

Each step is the store behind an API operation, called as the principal that holds the permission:
the integration engineer registers the three connectors (API-011), requests their validation (API-013), creates the
versions of the contract (API-030..054) and drafts it (API-020). A separate, resource-scoped publisher publishes it
(API-023). The operator admits the run (API-040). READ capabilities are registered by `CapabilityService`, because
no API route writes them. Fixed idempotency keys make a rerun replay, and a lookup by name makes it survive the
expiry of a key. Nothing is created with raw INSERT statements except the workspace limits and the audit rows that
belong to provisioning itself.

Validation runs in the worker, so the step waits for it (bounded) and reports the real state when it does not
finish. It never marks a revision validated.
"""

import os
import time
import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import UUID

from psycopg.types.json import Jsonb

from relayforge.application.connectors.capabilities import CapabilityRefused, CapabilityService
from relayforge.application.provisioning import settlement_workflow as flow
from relayforge.application.provisioning.errors import ProvisioningRefused
from relayforge.application.provisioning.ports import DemoPrepared
from relayforge.application.release_profile import ReleaseProfile
from relayforge.domain.ids import PrincipalId, TenantContext, TenantId
from relayforge.infrastructure.db.activation_api_store import ActivationApiStore
from relayforge.infrastructure.db.artifact_store import ArtifactStore
from relayforge.infrastructure.db.capability_store import PgCapabilityStore
from relayforge.infrastructure.db.connector_store import ConnectorStore
from relayforge.infrastructure.db.contract_store import ContractStore
from relayforge.infrastructure.db.eval_api_store import EvalApiStore, EvalSettings
from relayforge.infrastructure.db.mutations import Caller, StoreError
from relayforge.infrastructure.db.policy_store import PolicyStore, PrivacyStore
from relayforge.infrastructure.db.pool import ConnectionProvider
from relayforge.infrastructure.db.profile_store import ModelProfileStore, PromptVersionStore
from relayforge.infrastructure.db.run_store import RunStore
from relayforge.infrastructure.db.tenant_context import tenant_transaction
from relayforge.infrastructure.evaluation import PgEvalAdmin
from relayforge.infrastructure.evaluation.files import load_dataset_dir

DEMO_CONNECTOR = flow.LEDGER_CONNECTOR
SETTLED = ("VALIDATED", "SHADOW_READY")
TERMINAL = (*SETTLED, "FAILED", "STALE", "REVOKED")
# Limits of a synthetic workspace. They are written only where the workspace has none, never over a setting.
DEMO_LIMITS = {
    "max_concurrent_runs": 5, "max_runs_per_hour": 60,
    "max_artifact_bytes_each": 1_048_576, "max_artifact_bytes_total": 67_108_864,
}  # fmt: skip
MAX_CONCURRENT_RUNS_ENV = "RELAYFORGE_DEMO_MAX_CONCURRENT_RUNS"


def demo_limits(env: Mapping[str, str] | None = None) -> dict[str, int]:
    """DEMO_LIMITS with `max_concurrent_runs` taken from RELAYFORGE_DEMO_MAX_CONCURRENT_RUNS (1..50) when set."""
    source = os.environ if env is None else env
    limits = dict(DEMO_LIMITS)
    raw = (source.get(MAX_CONCURRENT_RUNS_ENV) or "").strip()
    if raw:
        if not raw.isascii() or not raw.isdigit() or not 1 <= int(raw) <= 50:
            raise ProvisioningRefused("DEMO_LIMIT_INVALID", f"{MAX_CONCURRENT_RUNS_ENV} must be a whole number from 1 to 50")
        limits["max_concurrent_runs"] = int(raw)
    return limits


POLL_SECONDS = 2.0
EVAL_ENDED = ("COMPLETED", "FAILED", "INCONCLUSIVE")
ACTIVATION_DAYS = 7

Conn = "psycopg.Connection[TupleRow]"


@dataclass(frozen=True)
class EvalConfig:
    """The deployment's evaluation inputs: the owner-frozen dataset directory and the declared thresholds."""

    dataset_dir: Path
    settings: EvalSettings


def _refused(prefix: str, error: StoreError | CapabilityRefused) -> ProvisioningRefused:
    detail = getattr(error, "field_errors", None)
    extra = f" ({detail[0]['field']}: {detail[0]['code']})" if detail else ""
    return ProvisioningRefused(f"DEMO_{prefix}{error.code}", f"{error}{extra}")


class PgDemoSteps:
    def __init__(
        self,
        connect: ConnectionProvider,
        *,
        connector_bodies: Mapping[str, dict[str, Any]] | None = None,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
        evaluation: EvalConfig | None = None,
        release_profile: ReleaseProfile = ReleaseProfile.STANDARD,
        gemini_advisory: bool = False,
    ) -> None:
        self._connect = connect
        self._evaluation = evaluation
        self._release_profile = release_profile
        self._gemini_advisory = gemini_advisory
        self._bodies = dict(connector_bodies) if connector_bodies else flow.connector_bodies()
        self._sleep, self._clock = sleep, clock
        self._connectors = ConnectorStore(connect)
        self._contracts = ContractStore(connect)
        self._policies = PolicyStore(connect)
        self._privacy = PrivacyStore(connect)
        self._profiles = ModelProfileStore(connect)
        self._prompts = PromptVersionStore(connect)
        self._artifacts = ArtifactStore(connect)
        self._runs = RunStore(connect, release_profile=release_profile)
        self._capabilities = CapabilityService(PgCapabilityStore(connect))

    # ---- reads --------------------------------------------------------------------------------------------
    def _query(self, tenant: UUID, sql: str, params: tuple[Any, ...]) -> list[tuple[Any, ...]]:
        with self._connect() as conn, tenant_transaction(conn, tenant):
            return conn.execute(sql, params).fetchall()

    def _latest_by_name(self, tenant: UUID, table: str, name: str) -> tuple[Any, ...] | None:
        if table not in {"prompt_versions", "model_profiles", "policy_versions", "privacy_versions"}:
            raise ValueError(table)
        rows = self._query(
            tenant,
            f"SELECT id, version_no FROM {table} WHERE tenant_id = %s AND name = %s"  # noqa: S608
            " ORDER BY version_no DESC LIMIT 1",
            (tenant, name),
        )
        return rows[0] if rows else None

    # ---- steps --------------------------------------------------------------------------------------------
    def prepare(self, tenant_id: UUID, engineer_id: UUID, *, wait_seconds: float) -> DemoPrepared:
        engineer = Caller(tenant_id, engineer_id, "provisioning-demo")
        steps: dict[str, object] = {}
        limits = self._limits(tenant_id, engineer_id)
        steps["workspace_limits"] = limits
        revisions, connector_steps = self._connectors_registered(engineer, tenant_id)
        steps.update(connector_steps)
        # The stored capability is what the validation checks, so it exists before validation is requested.
        capabilities = self._register_capabilities(tenant_id, engineer_id, revisions)
        steps["capabilities"] = {
            "status": "REGISTERED",
            "capability_ids": {r: str(c) for r, c in capabilities.items()},
        }
        steps["validation"] = self._request_validations(engineer, tenant_id, revisions)
        states = self._await_validation(tenant_id, revisions, wait_seconds)
        steps["validation"] = {
            **steps["validation"],  # type: ignore[dict-item]
            "status": "VALIDATED" if all(s in SETTLED for s in states.values()) else "PENDING",
            "states": states,
        }
        failed = {r: s for r, s in states.items() if s in ("FAILED", "STALE", "REVOKED")}
        if failed or any(s not in SETTLED for s in states.values()):
            reason = (
                "validation failed for: " + ", ".join(sorted(failed))
                if failed
                else "validation of the connector revisions has not finished (the relay and the worker run it)"
            )
            versions = self._versions(engineer, tenant_id, capabilities)
            steps["versions"] = {"status": "APPROVED", **{k: str(v) for k, v in versions.items()}}
            steps["contract_draft"] = {"status": "NOT_AVAILABLE", "reason": reason}
            return DemoPrepared(steps)
        versions = self._versions(engineer, tenant_id, capabilities)
        steps["versions"] = {"status": "APPROVED", **{k: str(v) for k, v in versions.items()}}
        contract = self._draft(engineer, tenant_id, capabilities, versions)
        steps["contract_draft"] = {
            "status": "PUBLISHED" if contract["published"] else "DRAFT",
            "contract_id": str(contract["contract_id"]),
            "draft_revision_id": str(contract["draft_id"]) if contract["draft_id"] else None,
        }
        return DemoPrepared(
            steps,
            contract["contract_id"],
            contract["draft_id"],
            contract["published"],
        )

    def publish(self, tenant_id: UUID, publisher_id: UUID, contract_id: UUID, draft_id: UUID) -> UUID:
        caller = Caller(tenant_id, publisher_id, "provisioning-demo")
        try:
            revision = self._contracts.get_revision(caller, contract_id, draft_id)
            current = self._query(
                tenant_id,
                "SELECT revision FROM contracts WHERE tenant_id = %s AND id = %s",
                (tenant_id, contract_id),
            )[0][0]
            self._contracts.publish(
                caller,
                contract_id,
                f"demo-publish-{draft_id}",
                int(current),
                draft_id,
                revision["content_hash"],
            )
        except StoreError as refused:
            raise _refused("PUBLISH_", refused) from refused
        return draft_id

    def ensure_eval_dataset(self, tenant_id: UUID, engineer_id: UUID) -> UUID | None:
        config = self._evaluation
        if config is None or config.settings.thresholds is None:
            return None
        try:
            bundle = load_dataset_dir(config.dataset_dir)
        except Exception as exc:  # DatasetError or unreadable files: the reason is the message, never data
            raise ProvisioningRefused("DEMO_EVAL_DATASET_INVALID", f"the dataset is unreadable: {exc}"[:300]) from exc
        found = self._query(
            tenant_id,
            "SELECT id, content_hash FROM eval_datasets WHERE tenant_id = %s AND name = %s AND version_no = %s",
            (tenant_id, bundle.name, bundle.version_no),
        )
        if found:
            if bytes(found[0][1]) != bytes(bundle.content_hash):
                raise ProvisioningRefused(
                    "DEMO_EVAL_DATASET_CHANGED", "the stored dataset version differs from the mounted one"
                )
            return found[0][0]  # type: ignore[no-any-return]
        ctx = TenantContext(TenantId(tenant_id), PrincipalId(engineer_id), "provisioning-demo")
        return PgEvalAdmin(self._connect).register_dataset(ctx, bundle, engineer_id)

    def start_eval_run(
        self, tenant_id: UUID, evaluator_id: UUID, dataset_id: UUID, revision_id: UUID
    ) -> Mapping[str, object]:
        assert self._evaluation is not None  # noqa: S101 (ensure_eval_dataset returned an id)
        existing = self._query(
            tenant_id,
            "SELECT id, state FROM eval_runs WHERE tenant_id = %s AND dataset_id = %s AND contract_revision_id = %s"
            " AND kind = 'OFFLINE' ORDER BY created_at, id LIMIT 1",
            (tenant_id, dataset_id, revision_id),
        )
        if existing:
            return {"status": "EXISTS", "eval_run_id": str(existing[0][0]), "state": existing[0][1]}
        caller = Caller(tenant_id, evaluator_id, "provisioning-demo")
        store = EvalApiStore(self._connect, self._evaluation.settings)
        try:
            out = store.create_run(
                caller, f"demo-eval-run-{revision_id}",
                {"kind": "OFFLINE", "dataset_id": dataset_id, "contract_revision_id": revision_id},
            )
        except StoreError as refused:
            raise _refused("EVAL_", refused) from refused
        return {"status": "REQUESTED", "eval_run_id": out.body["eval_run_id"], "state": "QUEUED"}

    def await_eval_run(self, tenant_id: UUID, eval_run_id: UUID, *, wait_seconds: float) -> Mapping[str, object]:
        deadline = self._clock() + max(0.0, wait_seconds)
        while True:
            row = self._query(
                tenant_id, "SELECT state, summary FROM eval_runs WHERE tenant_id = %s AND id = %s",
                (tenant_id, eval_run_id),
            )[0]
            if row[0] in EVAL_ENDED or self._clock() >= deadline:
                break
            self._sleep(POLL_SECONDS)
        decision = (row[1] or {}).get("decision_inputs", {}) if isinstance(row[1], dict) else {}
        return {
            "state": row[0],
            "verdict": decision.get("verdict"),
            "reasons": list(decision.get("reasons", []))[:10],
        }

    def activate(
        self, tenant_id: UUID, activator_id: UUID, revision_id: UUID, eval_run_id: UUID
    ) -> Mapping[str, object]:
        if self._release_profile is ReleaseProfile.L1_SHADOW:
            return {"status": "DEFERRED", "reason": "Activation publication is unavailable in L1 Shadow"}
        existing = self._query(
            tenant_id,
            "SELECT id, status FROM activations WHERE tenant_id = %s AND contract_revision_id = %s"
            " AND eval_run_id = %s ORDER BY created_at DESC, id LIMIT 1",
            (tenant_id, revision_id, eval_run_id),
        )
        if existing:
            return {"status": "EXISTS", "activation_id": str(existing[0][0]), "activation_status": existing[0][1]}
        capabilities = [
            r[0] for r in self._query(
                tenant_id,
                "SELECT capability_id FROM contract_revision_capabilities WHERE tenant_id = %s"
                " AND contract_revision_id = %s ORDER BY capability_id",
                (tenant_id, revision_id),
            )
        ]
        body = {
            "contract_revision_id": str(revision_id), "eval_run_id": str(eval_run_id),
            "capability_ids": [str(c) for c in capabilities], "scope": {"modes": ["live"]},
            "expires_at": (datetime.now(UTC) + timedelta(days=ACTIVATION_DAYS)).isoformat(),
        }
        try:
            out = ActivationApiStore(self._connect).publish(
                Caller(tenant_id, activator_id, "provisioning-demo"), f"demo-activation-{revision_id}-{eval_run_id}",
                body,
            )
        except StoreError as refused:
            raise _refused("ACTIVATION_", refused) from refused
        return {"status": "ACTIVATED", "activation_id": out.body["id"], "activation_status": out.body["status"]}

    def start_run(self, tenant_id: UUID, operator_id: UUID, revision_id: UUID) -> Mapping[str, object]:
        caller = Caller(tenant_id, operator_id, "provisioning-demo")
        existing = self._query(
            tenant_id,
            "SELECT id, status FROM runs WHERE tenant_id = %s AND contract_revision_id = %s AND requested_by = %s"
            " AND mode = 'shadow' ORDER BY created_at, id LIMIT 1",
            (tenant_id, revision_id, operator_id),
        )
        if existing:
            return {"status": "EXISTS", "shadow_run_id": str(existing[0][0]), "run_status": existing[0][1]}
        if not self._runs.has_permission(tenant_id, operator_id, "run:create"):
            raise ProvisioningRefused("DEMO_RUN_FORBIDDEN", "the operator lacks run:create")
        body = flow.run_body(revision_id)
        body["contract_revision"] = revision_id
        try:
            out = self._runs.admit_run(caller, f"demo-shadow-run-{revision_id}", body)
        except Exception as refused:  # RunError lives beside the store, its code is the reason
            code = getattr(refused, "code", type(refused).__name__)
            raise ProvisioningRefused("DEMO_RUN_" + str(code), "the run was not admitted") from refused
        return {"status": "ADMITTED", "shadow_run_id": out.body["run_id"], "run_status": out.body["status"]}

    # ---- parts --------------------------------------------------------------------------------------------
    def _limits(self, tenant: UUID, actor: UUID) -> Mapping[str, object]:
        with self._connect() as conn, tenant_transaction(conn, tenant):
            row = conn.execute(
                "SELECT max_concurrent_runs, max_runs_per_hour, max_artifact_bytes_each, max_artifact_bytes_total"
                " FROM workspace_settings WHERE tenant_id = %s FOR UPDATE",
                (tenant,),
            ).fetchone()
            if row is None:
                raise ProvisioningRefused("WORKSPACE_NOT_PROVISIONED", "the workspace has no settings row")
            wanted = demo_limits()
            missing = {k: v for (k, v), cur in zip(wanted.items(), row, strict=True) if cur is None}
            if not missing:
                return {"status": "EXISTS"}
            assignments = ", ".join(f"{k} = %s" for k in missing)  # keys are the constants of DEMO_LIMITS
            conn.execute(
                f"UPDATE workspace_settings SET {assignments}, revision = revision + 1, updated_at = now()"  # noqa: S608
                " WHERE tenant_id = %s",
                (*missing.values(), tenant),
            )
            conn.execute(
                "INSERT INTO audit_events (tenant_id, id, event_type, actor_kind, actor_principal_id, decision,"
                " rule_ids, data) VALUES (%s,%s,'provisioning.workspace_limits_set','SYSTEM',%s,'ALLOW',%s,%s)",
                (tenant, uuid.uuid4(), actor, ["provisioning:demo"], Jsonb({"limits": missing})),
            )
            return {"status": "SET", "limits": missing}

    def _connectors_registered(
        self, engineer: Caller, tenant: UUID
    ) -> tuple[dict[str, UUID], dict[str, object]]:
        revisions: dict[str, UUID] = {}
        instances: dict[str, str] = {}
        created_any = False
        for role, body in self._bodies.items():
            found = self._query(
                tenant,
                "SELECT i.id, r.id FROM connector_instances i JOIN connector_revisions r"
                " ON r.tenant_id = i.tenant_id AND r.connector_id = i.id WHERE i.tenant_id = %s AND i.name = %s"
                " ORDER BY r.revision_no DESC LIMIT 1",
                (tenant, body["name"]),
            )
            if found:
                connector_id, revision_id = found[0]
            else:
                try:
                    created = self._connectors.create_connector(engineer, f"demo-connector-{role}-{tenant}", body)
                except StoreError as refused:
                    raise _refused("", refused) from refused
                connector_id = UUID(str(created.body["id"]))
                revision_id = UUID(str(created.body["latest_revision"]["id"]))
                created_any = True
            revisions[role] = revision_id
            instances[role] = str(connector_id)
        status = "REGISTERED" if created_any else "EXISTS"
        return revisions, {
            "connector_instance": {"status": status, "connector_ids": instances, "connector_id": instances["ledger"]},
            "connector_revision": {
                "status": status,
                "connector_revision_ids": {r: str(v) for r, v in revisions.items()},
                "connector_revision_id": str(revisions["ledger"]),
            },
        }

    def _request_validations(
        self, engineer: Caller, tenant: UUID, revisions: Mapping[str, UUID]
    ) -> dict[str, object]:
        """Request validation of every revision that is still REGISTERED. The others are already in flight or
        settled, and the store would refuse a second request."""
        requested: dict[str, object] = {}
        for role, revision_id in revisions.items():
            row = self._query(
                tenant,
                "SELECT connector_id, lifecycle_state FROM connector_revisions WHERE tenant_id = %s AND id = %s",
                (tenant, revision_id),
            )[0]
            if row[1] != "REGISTERED":  # already requested: report the stored validation, request nothing
                stored = self._query(
                    tenant,
                    "SELECT id FROM validation_reports WHERE tenant_id = %s AND subject_type = 'CONNECTOR_REVISION'"
                    " AND subject_id = %s ORDER BY created_at DESC, id LIMIT 1",
                    (tenant, revision_id),
                )
                if stored:
                    requested[role] = {"validation_id": str(stored[0][0]), "replayed": True}
                continue
            try:
                out = self._connectors.request_validation(
                    engineer, row[0], f"demo-validation-{role}-{tenant}", revision_id
                )
            except StoreError as refused:
                raise _refused("", refused) from refused
            requested[role] = {"validation_id": str(out.body["validation_id"]), "replayed": out.replayed}
        first = next(iter(requested.values()), None)
        return {
            "status": "REQUESTED",
            "requested": requested,
            **({"validation_id": first["validation_id"], "replayed": first["replayed"]} if first else {}),  # type: ignore[index]
        }

    def _await_validation(
        self, tenant: UUID, revisions: Mapping[str, UUID], wait_seconds: float
    ) -> dict[str, str]:
        deadline = self._clock() + max(0.0, wait_seconds)
        while True:
            states = {
                role: self._query(
                    tenant,
                    "SELECT lifecycle_state FROM connector_revisions WHERE tenant_id = %s AND id = %s",
                    (tenant, rev),
                )[0][0]
                for role, rev in revisions.items()
            }
            if all(s in TERMINAL for s in states.values()) or self._clock() >= deadline:
                return states
            self._sleep(POLL_SECONDS)

    def _register_capabilities(
        self, tenant: UUID, engineer_id: UUID, revisions: Mapping[str, UUID]
    ) -> dict[str, UUID]:
        out: dict[str, UUID] = {}
        for role, revision in revisions.items():
            try:
                out[role] = self._capabilities.register_read(tenant, revision, engineer_id).capability_id
            except CapabilityRefused as refused:
                raise _refused("CAPABILITY_", refused) from refused
        return out

    def _versions(self, engineer: Caller, tenant: UUID, capabilities: Mapping[str, UUID]) -> dict[str, UUID]:
        model_profile = flow.model_profile_body(gemini=self._gemini_advisory)
        try:
            return {
                "prompt_version_id": self._prompt(engineer, tenant),
                "model_profile_id": self._ensure(
                    tenant,
                    "model_profiles",
                    model_profile["name"],
                    model_profile,
                    lambda body, key: self._profiles.create_profile(engineer, key, body),
                    key_suffix="-gemini" if self._gemini_advisory else "",
                ),
                "privacy_version_id": self._ensure(
                    tenant,
                    "privacy_versions",
                    flow.PRIVACY_NAME,
                    flow.privacy_body(),
                    lambda body, key: self._privacy.create_privacy(engineer, key, body),
                ),
                "policy_version_id": self._policy(engineer, tenant, capabilities),
            }
        except StoreError as refused:
            raise _refused("VERSION_", refused) from refused

    def _ensure(
        self,
        tenant: UUID,
        table: str,
        name: str,
        body: dict[str, Any],
        create: Callable[[dict[str, Any], str], Any],
        *,
        key_suffix: str = "",
    ) -> UUID:
        found = self._latest_by_name(tenant, table, name)
        if found:
            return found[0]  # type: ignore[no-any-return]
        return UUID(str(create(body, f"demo-{table}-{tenant}{key_suffix}").body["id"]))

    def _prompt(self, engineer: Caller, tenant: UUID) -> UUID:
        found = self._latest_by_name(tenant, "prompt_versions", flow.PROMPT_NAME)
        if found:
            return found[0]  # type: ignore[no-any-return]
        artifact = self._artifacts.upload(
            engineer,
            f"demo-prompt-template-{tenant}",
            content=flow.PROMPT_TEXT.encode(),
            content_type="text/plain",
            kind="PROMPT_TEMPLATE",
            sensitivity="PUBLIC",
            original_name="settlement-explanation-prompt.txt",
            client_checksum=None,
        )
        created = self._prompts.create_prompt(
            engineer,
            f"demo-prompt-version-{tenant}",
            {
                "name": flow.PROMPT_NAME,
                "template_ref": UUID(str(artifact.body["id"])),
                "variables_schema": {},
            },
        )
        return UUID(str(created.body["id"]))

    def _policy(self, engineer: Caller, tenant: UUID, capabilities: Mapping[str, UUID]) -> UUID:
        rules = flow.policy_rules(capabilities)
        rows = self._query(
            tenant,
            "SELECT id, version_no, rules FROM policy_versions WHERE tenant_id = %s AND name = %s"
            " ORDER BY version_no DESC LIMIT 1",
            (tenant, flow.POLICY_NAME),
        )
        if rows and rows[0][2] == rules:
            return rows[0][0]  # type: ignore[no-any-return]
        body: dict[str, Any] = {"name": flow.POLICY_NAME, "rules": rules}
        if rows:
            body["base_version_no"] = int(rows[0][1])
        key = f"demo-policy-{tenant}-{rows[0][1] if rows else 0}"
        return UUID(str(self._policies.create_policy(engineer, key, body).body["id"]))

    def _draft(
        self, engineer: Caller, tenant: UUID, capabilities: Mapping[str, UUID], versions: Mapping[str, UUID]
    ) -> dict[str, Any]:
        name = flow.GEMINI_CONTRACT_NAME if self._gemini_advisory else flow.CONTRACT_NAME
        found = self._query(tenant, "SELECT id FROM contracts WHERE tenant_id = %s AND name = %s", (tenant, name))
        if found:
            try:
                current = self._contracts.get_contract(engineer, found[0][0])
            except StoreError as refused:
                raise _refused("CONTRACT_", refused) from refused
            published, draft = current["latest_published_revision_id"], current["draft_revision_id"]
            return {
                "contract_id": found[0][0],
                "draft_id": UUID(draft) if draft else None,
                "published": UUID(published) if published else None,
            }
        draft_body = flow.contract_draft(
            list(capabilities.values()),
            prompt=versions["prompt_version_id"],
            profile=versions["model_profile_id"],
            policy=versions["policy_version_id"],
            privacy=versions["privacy_version_id"],
            gemini=self._gemini_advisory,
        )
        try:
            key = f"demo-gemini-contract-{tenant}" if self._gemini_advisory else f"demo-contract-{tenant}"
            created = self._contracts.create_contract(engineer, key, name, draft_body)
        except StoreError as refused:
            raise _refused("CONTRACT_", refused) from refused
        return {
            "contract_id": UUID(str(created.body["id"])),
            "draft_id": UUID(str(created.body["draft_revision_id"])),
            "published": None,
        }
