"""Validation targets: connector revisions wired to the real system with the READ credential only (TASK-23).

The target is built in the worker from the stored revision. It resolves `read_secret_ref` and nothing else
(INV-14, D-A11): the write reference is compared, never resolved. All reads go through the Forge
registry, so the
default-deny policy decision, input validation and the output privacy filter apply to validation as to
any read.
The policy is a validation-only SHADOW allow rule for exactly the revision's own capability.

SQL is implemented. Other protocols answer `CheckNotRun`, so a REST, MCP or file revision ends
INCONCLUSIVE and
never SHADOW_READY until its target exists.
"""

from __future__ import annotations

import asyncio
import json
import time
import uuid
from collections.abc import Mapping, Sequence
from typing import Any

import psycopg
from psycopg import conninfo, errors

from relayforge.application.connectors.validation import (
    CheckFailed,
    CheckNotRun,
    RevisionSnapshot,
    Sample,
    ValidationTarget,
)
from relayforge.application.ports.core import PrivacyFilter
from relayforge.application.ports.secrets import SecretError, SecretResolver
from relayforge.application.ports.types import FilterRequest, ReadCall
from relayforge.domain.descriptor import AdapterDescriptor
from relayforge.domain.ids import CapabilityId, PrincipalId, TenantContext
from relayforge.domain.policy import PolicyEffect, PolicyRule, PolicySet
from relayforge.domain.values import DataClassification, EffectClass, RunMode
from relayforge.forge.descriptors import read_descriptor
from relayforge.forge.errors import PolicyDenied, PrivacyBlocked, Rejected, UpstreamError
from relayforge.forge.registry import ForgeRegistry, ReadAuthorization
from relayforge.forge.sql import NamedQuery, SqlReadAdapter, SqlSource

_TYPES: Mapping[str, type] = {"str": str, "int": int, "bool": bool}
_CANARY_EMAIL = "validation.canary@example.com"
_CANARY_NOTE = f"Please contact {_CANARY_EMAIL} about the validation canary."
_TIMEOUT_QUERY = "rf_validation_timeout_probe"
_SAMPLE_ROWS = 100
_CONNECT_SECONDS = 5.0


class _ValidationPolicies:
    """Allow exactly the listed capabilities for SHADOW reads. Everything else is the default deny."""

    def __init__(self, rules: Sequence[PolicyRule]) -> None:
        self._rules = tuple(rules)

    async def policy_for(self, ctx: TenantContext) -> PolicySet:
        return PolicySet(ctx.tenant_id, 0, self._rules)


def _rule(descriptor: AdapterDescriptor, destination: str) -> PolicyRule:
    return PolicyRule(
        rule_id=f"validation-read-{descriptor.capability_key}",
        effect=PolicyEffect.ALLOW,
        capabilities=frozenset({descriptor.capability_id}),
        destinations=frozenset({destination}),
        data_classes=frozenset({descriptor.data_classification.value.lower()}),
        modes=frozenset({RunMode.SHADOW}),
        effects=frozenset({EffectClass.READ}),
    )


def _manifest_error(what: str) -> CheckNotRun:
    return CheckNotRun(f"manifest is not usable for validation: {what}")


async def privacy_canary_check(privacy: PrivacyFilter, ctx: TenantContext, what: str) -> str:
    res = await privacy.filter(ctx, FilterRequest({"note": _CANARY_NOTE}, "OUTPUT"))
    if not res.allowed:
        return "the privacy filter blocked a payload with a synthetic email address"
    if res.sanitized is None or _CANARY_EMAIL in json.dumps(res.sanitized, default=str):
        raise CheckFailed("a synthetic email address passed the privacy filter unchanged")
    return f"a synthetic email address was masked by the privacy filter used for {what}"


class SqlValidationTarget:
    def __init__(
        self,
        rev: RevisionSnapshot,
        secrets: SecretResolver,
        privacy: PrivacyFilter,
    ) -> None:
        m = rev.manifest
        try:
            endpoint = m["endpoint"]
            cap = m["capability"]
            probe = m["validation"]
            self._source = SqlSource(
                host=str(endpoint["host"]),
                port=int(endpoint["port"]),
                dbname=str(endpoint["dbname"]),
                user=str(endpoint["user"]),
                password_ref=str(rev.read_secret_ref["ref"]),
                sslmode=str(endpoint.get("sslmode", "verify-full")),
            )
            queries = [
                NamedQuery(
                    str(q["name"]),
                    str(q["sql"]),
                    {k: _TYPES[v] for k, v in dict(q.get("params", {})).items()},
                    q.get("tenant_param"),
                )
                for q in m["queries"]
            ]
            self._sample_query = str(probe["query"])
            self._sample_params: dict[str, Any] = dict(probe["params"])
            self._expected = tuple(str(f) for f in probe["expected_fields"])
            self._key = str(cap["key"])
            self._destination = str(cap["destination"])
            classification = DataClassification(str(cap["data_classification"]))
            resolver = str(cap.get("resource_resolver", "none"))
            adapter_id = str(cap["adapter_id"])
            self._timeout_ms = int(m.get("timeout_ms", 3000))
        except (KeyError, TypeError, ValueError) as exc:
            raise _manifest_error(type(exc).__name__) from exc
        if self._sample_query not in {q.name for q in queries}:
            raise _manifest_error("the sample query is not a registered named query")
        row = next((c for c in rev.capabilities if c.key == self._key), None)
        if row is None or row.effect_class != "READ" or row.credential_class != "READ":
            raise _manifest_error("the declared capability is not a stored READ capability")
        self._rev = rev
        self._secrets = secrets
        self._privacy = privacy
        self._ctx = TenantContext(
            tenant_id=rev.tenant_id,
            principal_id=PrincipalId(rev.requested_by),
            request_id=f"validation:{rev.report_id}",
        )
        self._descriptor = read_descriptor(
            adapter_id=adapter_id,
            capability_id=CapabilityId(row.capability_id),
            capability_key=row.key,
            capability_version=row.version,
            data_classification=classification,
            input_schema={},
            output_schema={},
            egress_requirements={"host": self._source.host, "port": self._source.port},
            resource_resolver=resolver,
            timeout_ms=self._timeout_ms,
        )
        self._auth = ReadAuthorization(RunMode.SHADOW, frozenset({self._descriptor.capability_id}))
        policies = _ValidationPolicies([_rule(self._descriptor, self._destination)])
        self._registry = ForgeRegistry(policies, privacy)
        self._registry.register(
            rev.tenant_id,
            self._descriptor,
            SqlReadAdapter(self._source, secrets, queries, timeout_ms=self._timeout_ms, max_rows=1000),
            self._destination,
        )
        # The timeout probe is a separate, never persisted capability on the same source with the same
        # credential. It runs through its own registry and policy, so it is no shortcut around the pipeline.
        self._slow_seconds = self._timeout_ms // 1000 + 2
        slow_desc = read_descriptor(
            adapter_id=adapter_id + ".timeout-probe",
            capability_id=CapabilityId(uuid.uuid4()),
            capability_key="validation.timeout_probe",
            data_classification=classification,
            input_schema={},
            output_schema={},
            egress_requirements={"host": self._source.host, "port": self._source.port},
            resource_resolver="none",
            timeout_ms=self._timeout_ms,
        )
        self._slow_cap = slow_desc
        self._slow_registry = ForgeRegistry(
            _ValidationPolicies([_rule(slow_desc, self._destination)]), privacy
        )
        self._slow_registry.register(
            rev.tenant_id,
            slow_desc,
            SqlReadAdapter(
                self._source,
                secrets,
                [
                    NamedQuery(
                        _TIMEOUT_QUERY,
                        "SELECT pg_sleep(%(seconds)s::double precision)::text AS slept",
                        {"seconds": int},
                    )
                ],
                timeout_ms=self._timeout_ms,
                max_rows=1,
            ),
            self._destination,
        )

    @property
    def descriptors(self) -> Sequence[AdapterDescriptor]:
        return self._registry.descriptors(self._ctx)

    def _call(self, query: str, params: Mapping[str, Any], max_rows: int) -> ReadCall:
        return ReadCall(
            self._descriptor.capability_id,
            self._descriptor.capability_version,
            {"query": query, "params": dict(params)},
            max_rows,
        )

    async def _read(self, max_rows: int) -> tuple[list[Mapping[str, Any]], bool]:
        try:
            res = await self._registry.read(
                self._ctx, self._call(self._sample_query, self._sample_params, max_rows), self._auth
            )
        except PolicyDenied as exc:
            raise CheckFailed("policy denied the validation read: " + ",".join(exc.rule_ids)) from exc
        except PrivacyBlocked as exc:
            raise CheckFailed("the privacy filter blocked the sample") from exc
        except Rejected as exc:
            raise CheckFailed("the sample call was rejected before it reached the source") from exc
        except UpstreamError as exc:
            raise CheckFailed(f"the source refused or failed the authenticated read ({exc.code})") from exc
        rows = res.data.get("rows")
        if not isinstance(rows, list):
            raise CheckFailed("the response has no rows list")
        return rows, res.truncated

    async def connectivity(self) -> str:
        try:
            _, writer = await asyncio.wait_for(
                asyncio.open_connection(self._source.host, self._source.port), _CONNECT_SECONDS
            )
        except (OSError, TimeoutError) as exc:
            raise CheckFailed(f"the source did not accept a TCP connection ({type(exc).__name__})") from exc
        writer.close()
        await writer.wait_closed()
        return f"TCP connection to {self._source.host}:{self._source.port} accepted"

    async def sample(self) -> Sample:
        rows, _ = await self._read(_SAMPLE_ROWS)
        return Sample(rows=rows, expected_fields=self._expected)

    async def invalid_input(self) -> str:
        bad = (
            self._call("rf_no_such_query", {}, 1),
            self._call(self._sample_query, {**self._sample_params, "rf_unexpected": 1}, 1),
        )
        for call in bad:
            try:
                await self._registry.read(self._ctx, call, self._auth)
            except Rejected:
                continue
            except Exception as exc:
                raise CheckFailed(f"invalid input was not rejected cleanly ({type(exc).__name__})") from exc
            raise CheckFailed("invalid input reached the source and returned data")
        return "an unknown query and an unexpected parameter were rejected before the source was called"

    async def timeout(self) -> str:
        slow_auth = ReadAuthorization(RunMode.SHADOW, frozenset({self._slow_cap.capability_id}))
        call = ReadCall(
            self._slow_cap.capability_id,
            self._slow_cap.capability_version,
            {"query": _TIMEOUT_QUERY, "params": {"seconds": self._slow_seconds}},
            1,
        )
        started = time.monotonic()
        try:
            await self._slow_registry.read(self._ctx, call, slow_auth)
        except UpstreamError as exc:
            elapsed = time.monotonic() - started
            if exc.code != "TIMEOUT":
                raise CheckFailed(f"the slow call failed with {exc.code}, not TIMEOUT") from exc
            if elapsed >= self._slow_seconds:
                raise CheckFailed("the timeout fired only after the slow call finished") from exc
            return (
                f"a {self._slow_seconds}s call ended with TIMEOUT after {elapsed:.1f}s "
                f"(limit {self._timeout_ms} ms)"
            )
        raise CheckFailed("a call slower than the timeout was not stopped")

    async def row_limit(self) -> str:
        full, _ = await self._read(_SAMPLE_ROWS)
        if len(full) < 2:
            raise CheckNotRun("the sample returns fewer than 2 rows, so the row limit cannot be observed")
        limited, truncated = await self._read(1)
        if len(limited) != 1 or not truncated:
            raise CheckFailed("max_rows=1 did not limit the result and flag truncation")
        return f"max_rows=1 returned 1 of {len(full)} row(s) and flagged truncation"

    async def privacy_canary(self) -> str:
        return await privacy_canary_check(self._privacy, self._ctx, "this connector's reads")

    async def write_probe(self) -> str:
        """Try to create a table with the read credential, in a transaction forced to READ WRITE, then
        roll back.

        The role is read-only by its own settings, so the explicit READ WRITE removes that default and the
        refusal has to come from the privileges themselves. If the target accepts, the transaction is rolled
        back and the check fails.
        """
        try:
            password = self._secrets.resolve(self._source.password_ref).reveal()
        except SecretError as exc:
            raise CheckFailed("the read credential is unavailable") from exc
        s = self._source
        dsn = conninfo.make_conninfo(
            host=s.host,
            port=s.port,
            dbname=s.dbname,
            user=s.user,
            password=password,
            sslmode=s.sslmode,
            connect_timeout=int(_CONNECT_SECONDS),
        )
        table = "rf_validation_probe_" + uuid.uuid4().hex
        try:
            async with await psycopg.AsyncConnection.connect(dsn) as conn:
                created = False
                try:
                    await conn.execute("SET TRANSACTION READ WRITE")
                    await conn.execute(f'CREATE TABLE "{table}" (x integer)')  # noqa: S608
                    created = True
                except (errors.InsufficientPrivilege, errors.ReadOnlySqlTransaction):
                    return "the target refused a write with the read credential"
                finally:
                    await conn.rollback()
                if created:
                    raise CheckFailed("the read credential could create a table (rolled back)")
        except psycopg.Error as exc:
            raise CheckNotRun(f"the write probe could not run ({type(exc).__name__})") from exc
        raise CheckNotRun("the write probe ended without an observation")


class SqlTargetFactory:
    """Builds targets for SQL revisions. Other protocols are reported as not testable."""

    def __init__(self, secrets: SecretResolver, privacy: PrivacyFilter) -> None:
        self._secrets = secrets
        self._privacy = privacy

    async def build(self, revision: RevisionSnapshot) -> ValidationTarget:
        if revision.protocol != "SQL":
            raise CheckNotRun(f"no validation target exists for protocol {revision.protocol}")
        return SqlValidationTarget(revision, self._secrets, self._privacy)


__all__ = ["SqlTargetFactory", "SqlValidationTarget"]
