"""Execute the approved CI SQL capability through Forge for a persisted shadow READ step."""

import asyncio
import json
from collections.abc import Mapping
from typing import Any
from uuid import UUID

import psycopg

from relayforge.application.ports.core import PrivacyFilter
from relayforge.application.ports.secrets import SecretResolver
from relayforge.application.ports.types import ReadCall
from relayforge.application.provisioning.ci_fixture import sql_manifest
from relayforge.application.provisioning.guard import CI_FIXTURE_WORKSPACE
from relayforge.domain.ids import CapabilityId, PrincipalId, TenantContext, TenantId
from relayforge.domain.policy import PolicyEffect, PolicyRule, PolicySet
from relayforge.domain.values import DataClassification, EffectClass, RunMode
from relayforge.forge.descriptors import read_descriptor
from relayforge.forge.errors import ForgeError
from relayforge.forge.registry import ForgeRegistry, ReadAuthorization
from relayforge.forge.sql import NamedQuery, SqlReadAdapter, SqlSource
from relayforge.infrastructure.db.mutations import has_permission
from relayforge.infrastructure.db.tenant_context import tenant_transaction
from relayforge.worker.activities.run_lifecycle import ReadStepResult

_FIXED_READ = """
 SELECT r.requested_by, r.input_refs, rev.step_graph, pv.version_no, pv.rules,
        cap.id, cap.capability_version, c.id, cr.manifest, cr.read_secret_ref, cr.network_scopes
 FROM runs r
 JOIN tenants t ON t.id = r.tenant_id
 JOIN steps s ON s.tenant_id = r.tenant_id AND s.run_id = r.id
     AND s.plan_revision_no = r.current_plan_revision
 JOIN contract_revisions rev ON rev.tenant_id = r.tenant_id AND rev.id = r.contract_revision_id
 JOIN policy_versions pv ON pv.tenant_id = r.tenant_id AND pv.id = rev.policy_version_id
 JOIN dependency_versions dep ON dep.tenant_id = pv.tenant_id AND dep.dep_id = pv.id
     AND dep.dep_type = 'POLICY'
 JOIN contract_revision_capabilities bound ON bound.tenant_id = rev.tenant_id
     AND bound.contract_revision_id = rev.id
 JOIN capabilities cap ON cap.tenant_id = bound.tenant_id AND cap.id = bound.capability_id
 JOIN connector_revisions cr ON cr.tenant_id = cap.tenant_id AND cr.id = cap.connector_revision_id
 JOIN connector_instances c ON c.tenant_id = cr.tenant_id AND c.id = cr.connector_id
 JOIN principals principal ON principal.tenant_id = r.tenant_id AND principal.id = r.requested_by
 WHERE r.tenant_id = %s AND r.id = %s AND s.id = %s AND t.slug = %s AND t.status = 'ACTIVE'
   AND r.mode = 'shadow' AND r.status = 'PLANNING' AND NOT r.pause_requested
   AND r.cancel_requested_at IS NULL AND s.kind = 'READ' AND s.state = 'ACTIVE'
   AND rev.state = 'PUBLISHED' AND pv.lifecycle = 'APPROVED'
   AND dep.state = 'CURRENT' AND dep.current_revision_no = pv.version_no
   AND cap.effect_class = 'READ' AND cap.credential_class = 'READ' AND cap.capability_key = %s
   AND cr.lifecycle_state = 'SHADOW_READY' AND cr.write_secret_ref IS NULL
   AND c.protocol = 'SQL' AND principal.status = 'ACTIVE'
   AND NOT EXISTS (SELECT 1 FROM connector_revisions newer
                   WHERE newer.tenant_id = cr.tenant_id AND newer.connector_id = c.id
                     AND newer.revision_no > cr.revision_no)
   AND EXISTS (SELECT 1 FROM memberships m WHERE m.tenant_id = r.tenant_id
               AND m.principal_id = principal.id AND m.status = 'ACTIVE')
 LIMIT 2
"""


def _policy(tenant: TenantId, version: int, rules: list[Mapping[str, Any]]) -> PolicySet:
    def selector(rule: Mapping[str, Any], key: str) -> list[str] | None:
        values = rule.get(key)
        if values is None:
            return None
        if not isinstance(values, list) or not all(isinstance(item, str) for item in values):
            raise ValueError("invalid policy selector")
        return values

    parsed = []
    for rule in rules:
        if not isinstance(rule, dict) or set(rule) - {
            "rule_id",
            "effect",
            "capabilities",
            "destinations",
            "data_classes",
            "modes",
            "effects",
        }:
            raise ValueError("invalid policy rule")
        capabilities = selector(rule, "capabilities")
        destinations = selector(rule, "destinations")
        classes = selector(rule, "data_classes")
        modes = selector(rule, "modes")
        effects = selector(rule, "effects")
        parsed.append(
            PolicyRule(
                rule_id=rule["rule_id"],
                effect=PolicyEffect(rule["effect"]),
                capabilities=None
                if capabilities is None
                else frozenset(CapabilityId(UUID(x)) for x in capabilities),
                destinations=None if destinations is None else frozenset(destinations),
                data_classes=None if classes is None else frozenset(classes),
                modes=None if modes is None else frozenset(RunMode(x) for x in modes),
                effects=None if effects is None else frozenset(EffectClass(x) for x in effects),
            )
        )
    return PolicySet(tenant, version, tuple(parsed))


class _PinnedPolicy:
    def __init__(self, policy: PolicySet) -> None:
        self._policy = policy

    async def policy_for(self, ctx: TenantContext) -> PolicySet:
        if self._policy.tenant_id != ctx.tenant_id:
            return PolicySet(ctx.tenant_id, 0)
        return self._policy


class CiSqlReadStepExecutor:
    """Support the single-step, named-query fixture without accepting arbitrary SQL or endpoints."""

    def __init__(self, dsn: str, secrets: SecretResolver, privacy: PrivacyFilter) -> None:
        self._dsn = dsn
        self._secrets = secrets
        self._privacy = privacy

    def _load(self, tenant: UUID, run: UUID, step: UUID, key: str) -> tuple[Any, ...] | None:
        with psycopg.connect(self._dsn) as conn, tenant_transaction(conn, tenant):
            rows = conn.execute(_FIXED_READ, (tenant, run, step, CI_FIXTURE_WORKSPACE, key)).fetchall()
            if len(rows) != 1:
                return None
            row = rows[0]
            if not all(
                has_permission(conn, tenant, row[0], permission, resource)
                for permission, resource in (
                    ("run:create", None),
                    ("connector:read", row[7]),
                    ("capability:read", row[5]),
                )
            ):
                return None
            return row

    async def execute(self, tenant_id: UUID, run_id: UUID, step_id: UUID) -> ReadStepResult:
        approved = sql_manifest()
        capability = approved["capability"]
        row = await asyncio.to_thread(self._load, tenant_id, run_id, step_id, capability["key"])
        if row is None:
            return ReadStepResult(False, "READ_BINDING_UNAVAILABLE")
        principal, refs, graph, version, rules, cap_id, cap_version, _, manifest, secret, scopes = row
        if (
            manifest != approved
            or secret != {"provider": "file", "ref": "example_pg_reader"}
            or scopes != ["example-postgres:5432"]
            or cap_version != 1
        ):
            return ReadStepResult(False, "READ_BINDING_UNAVAILABLE")
        try:
            steps = graph["steps"]
            params = approved["validation"]["params"]
            if len(steps) != 1 or steps[0]["capability_ids"] != [str(cap_id)] or refs["inputs"] != params:
                return ReadStepResult(False, "READ_BINDING_UNAVAILABLE")
            if not isinstance(rules, list):
                return ReadStepResult(False, "READ_POLICY_INVALID")
            tid = TenantId(tenant_id)
            policy = _policy(tid, version, rules)
        except (ValueError, KeyError, TypeError):
            return ReadStepResult(False, "READ_BINDING_INVALID")
        cid = CapabilityId(cap_id)
        endpoint = approved["endpoint"]
        source = SqlSource(**endpoint, password_ref=secret["ref"])
        query = approved["queries"][0]
        registry = ForgeRegistry(_PinnedPolicy(policy), self._privacy)
        registry.register(
            tid,
            read_descriptor(
                adapter_id="sql",
                capability_id=cid,
                capability_key=capability["key"],
                capability_version=cap_version,
                data_classification=DataClassification.INTERNAL,
                input_schema={},
                output_schema={},
                egress_requirements={"host": source.host, "port": source.port},
                resource_resolver="none",
                timeout_ms=3000,
            ),
            SqlReadAdapter(
                source,
                self._secrets,
                [NamedQuery(query["name"], query["sql"], {"business_date": str})],
                timeout_ms=3000,
                max_rows=1000,
            ),
            capability["destination"],
        )
        try:
            result = await registry.read(
                TenantContext(tid, PrincipalId(principal), str(step_id)),
                ReadCall(cid, cap_version, {"query": query["name"], "params": params}, 1000),
                ReadAuthorization(RunMode.SHADOW, frozenset({cid})),
            )
        except ForgeError:
            return ReadStepResult(False, "READ_REFUSED")
        if result.truncated:
            return ReadStepResult(False, "READ_TRUNCATED")
        return ReadStepResult(True, output_bytes=len(json.dumps(result.data, ensure_ascii=False).encode()))
