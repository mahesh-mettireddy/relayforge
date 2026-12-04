"""Validation targets of the credential-free protocols: FILE and BUILTIN (ADR-29).

Both run in the worker's own process, so every required check observes the real adapter through the
Forge registry. The registry is given a rule built for the validation call, not the pinned policy of a run.
What differs from a networked source is stated in each detail line: the connection check observes the
adapter's own limits, and the least-privilege check observes that Forge refuses to register the adapter
as WRITE (ADR-22).
A manifest that does not declare what a check needs makes the check "not run", never green.

FILE manifest: root (a logical name the operator maps to a directory), allowed_suffixes, max_bytes,
timeout_ms,
capability{key, adapter_id, destination, data_classification, resource_resolver},
validation{path, expected_fields}.
BUILTIN manifest: capability{...} for `compute.match_records`, validation{left, right, expected_fields}.
"""

from __future__ import annotations

import asyncio
import csv
import io
import json
import time
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import replace
from typing import Any

from relayforge.application.connectors.validation import (
    CheckFailed,
    CheckNotRun,
    RevisionSnapshot,
    Sample,
    TargetFactory,
    ValidationTarget,
)
from relayforge.application.ports.core import PrivacyFilter
from relayforge.application.ports.secrets import SecretResolver
from relayforge.application.ports.types import ReadCall
from relayforge.domain.descriptor import AdapterDescriptor
from relayforge.domain.ids import CapabilityId, PrincipalId, TenantContext
from relayforge.domain.values import CredentialClass, EffectClass, RunMode
from relayforge.forge.compute import MatchRecordsAdapter
from relayforge.forge.compute.match import MAX_RECORDS_PER_SIDE
from relayforge.forge.errors import PolicyDenied, PrivacyBlocked, Rejected
from relayforge.forge.files import FileReadAdapter
from relayforge.forge.registry import ForgeRegistry, ReadAuthorization
from relayforge.worker.activities.shadow_adapters import (
    BindingUnsupported,
    BoundCapability,
    FileRoots,
    build_adapter,
    build_descriptor,
)
from relayforge.worker.activities.validation_targets import (
    _rule,
    _ValidationPolicies,
    privacy_canary_check,
)

# The largest FILE byte limit a manifest may declare. A larger limit lets one read exhaust worker memory.
# The value is the engineering default pending an owner decision.
FILE_MAX_BYTES_CEILING = 16 * 1024 * 1024
_BAD_PATHS = ("../escape.csv", "/etc/passwd", "a\\b.csv", "dir/../x.csv", "program.exe")


def _not_run(what: str) -> CheckNotRun:
    return CheckNotRun(f"manifest is not usable for validation: {what}")


class LocalValidationTarget:
    def __init__(
        self,
        rev: RevisionSnapshot,
        secrets: SecretResolver,
        privacy: PrivacyFilter,
        roots: FileRoots,
    ) -> None:
        row = next((c for c in rev.capabilities if c.effect_class == "READ"), None)
        if row is None or row.credential_class != "READ" or len(rev.capabilities) != 1:
            raise _not_run("exactly one stored READ capability is required")
        self._protocol = rev.protocol
        self._cap = BoundCapability(
            row.capability_id, row.key, row.version, rev.protocol, rev.manifest, rev.read_secret_ref,
            rev.connector_id, rev.revision_id,
        )  # fmt: skip
        try:
            self._adapter = build_adapter(self._cap, secrets, roots)
            self._descriptor = build_descriptor(self._cap)
            self._destination = self._cap.destination
            probe = dict(rev.manifest["validation"])
            self._expected = tuple(str(f) for f in probe["expected_fields"])
            self._timeout_ms = int(rev.manifest.get("timeout_ms", 3000))
        except (BindingUnsupported, KeyError, TypeError, ValueError) as exc:
            raise _not_run(type(exc).__name__) from exc
        self._probe = probe
        self._roots = roots
        self._privacy = privacy
        self._ctx = TenantContext(rev.tenant_id, PrincipalId(rev.requested_by), f"validation:{rev.report_id}")
        self._auth = ReadAuthorization(RunMode.SHADOW, frozenset({self._descriptor.capability_id}))
        self._policies = _ValidationPolicies([_rule(self._descriptor, self._destination)])
        self._registry = ForgeRegistry(self._policies, privacy)
        self._registry.register(rev.tenant_id, self._descriptor, self._adapter, self._destination)
        self._call = self._sample_call()

    @property
    def descriptors(self) -> Sequence[AdapterDescriptor]:
        return self._registry.descriptors(self._ctx)

    def _sample_call(self) -> ReadCall:
        cid, version = self._descriptor.capability_id, self._descriptor.capability_version
        if self._protocol == "FILE":
            path = self._probe.get("path")
            if not isinstance(path, str):
                raise _not_run("validation.path is required")
            return ReadCall(cid, version, {"path": path}, 1000)
        left, right = self._probe.get("left"), self._probe.get("right")
        if not isinstance(left, list) or not isinstance(right, list):
            raise _not_run("validation.left and validation.right are required")
        return ReadCall(cid, version, {"left": left, "right": right}, 1000)

    def _at(self, arguments: Mapping[str, Any]) -> ReadCall:
        return ReadCall(
            self._descriptor.capability_id, self._descriptor.capability_version, dict(arguments), 1000
        )

    async def _read(self, call: ReadCall) -> Mapping[str, Any]:
        try:
            result = await self._registry.read(self._ctx, call, self._auth)
        except PolicyDenied as exc:
            raise CheckFailed("policy denied the validation read: " + ",".join(exc.rule_ids)) from exc
        except PrivacyBlocked as exc:
            raise CheckFailed("the privacy filter blocked the sample") from exc
        except Rejected as exc:
            raise CheckFailed(f"the sample call was rejected ({exc})") from exc
        return result.data

    async def connectivity(self) -> str:
        if self._protocol == "FILE":
            return "the configured file root is a directory the worker can open"
        return "the adapter runs in the worker process and needs no connection"

    async def sample(self) -> Sample:
        data = await self._read(self._call)
        if self._protocol == "BUILTIN":
            entries = data.get("entries")
            if not isinstance(entries, list):
                raise CheckFailed("the response has no entries list")
            return Sample(rows=entries, expected_fields=self._expected)
        text = data.get("text")
        if not isinstance(text, str):
            raise CheckFailed("the response has no text")
        path = str(self._call.arguments["path"])
        if path.endswith(".json"):
            try:
                doc = json.loads(text)
            except json.JSONDecodeError as exc:
                raise CheckFailed("the sample file is not JSON") from exc
            return Sample(rows=[doc] if isinstance(doc, dict) else [], expected_fields=self._expected)
        delimiter = "|" if path.endswith(".psv") else ","
        rows = list(csv.DictReader(io.StringIO(text, newline=""), delimiter=delimiter))
        return Sample(rows=rows, expected_fields=self._expected)

    async def invalid_input(self) -> str:
        if self._protocol == "FILE":
            bad = [self._at({"path": p}) for p in _BAD_PATHS]
        else:
            bad = [self._at({"left": []}), self._at({"left": [], "right": [], "unexpected": 1})]
        for call in bad:
            try:
                await self._registry.read(self._ctx, call, self._auth)
            except Rejected:
                continue
            except Exception as exc:
                raise CheckFailed(f"invalid input was not rejected cleanly ({type(exc).__name__})") from exc
            raise CheckFailed("invalid input was accepted")
        return f"{len(bad)} invalid call(s) were rejected before the adapter read anything"

    async def timeout(self) -> str:
        started = time.monotonic()
        try:
            await asyncio.wait_for(self._read(self._call), self._timeout_ms / 1000)
        except TimeoutError as exc:
            raise CheckFailed(f"the sample read did not finish within {self._timeout_ms} ms") from exc
        elapsed = (time.monotonic() - started) * 1000
        return f"the sample read finished in {elapsed:.0f} ms under a {self._timeout_ms} ms limit"

    async def row_limit(self) -> str:
        if self._protocol == "FILE":
            declared = self._cap.manifest.get("max_bytes")
            if declared is None:
                raise _not_run("a FILE manifest must declare max_bytes")
            if isinstance(declared, bool) or not isinstance(declared, int) or declared < 1:
                raise CheckFailed("max_bytes must be a positive integer")
            if declared > FILE_MAX_BYTES_CEILING:
                raise CheckFailed(f"max_bytes {declared} is above the ceiling {FILE_MAX_BYTES_CEILING}")
            sample = await self._read(self._call)  # the real adapter, through the registry, under its limit
            size = len(str(sample.get("text", "")).encode())
            if size > declared:
                raise CheckFailed("the sample file is larger than the declared byte limit")
            if size < 2:
                raise _not_run("the sample file is too small to probe the byte limit")
            tight = FileReadAdapter(
                self._roots.root(str(self._cap.manifest["root"])),
                allowed_suffixes=tuple(self._cap.manifest.get("allowed_suffixes", (".csv", ".psv", ".json"))),
                max_bytes=1,
            )
            try:
                await tight.read(self._ctx, self._call)
            except Rejected:
                return (
                    f"the declared limit is {declared} bytes (ceiling {FILE_MAX_BYTES_CEILING}), the real"
                    f" adapter read the sample of {size} bytes, and an adapter limited to 1 byte refuses it"
                )
            raise CheckFailed("a file above the byte limit was read")
        oversize = self._at({"left": [{}] * (MAX_RECORDS_PER_SIDE + 1), "right": []})
        if (await MatchRecordsAdapter().validate_input(oversize)).ok:
            raise CheckFailed("an input above the record limit was accepted")
        return f"an input above {MAX_RECORDS_PER_SIDE} records per side is rejected"

    async def privacy_canary(self) -> str:
        return await privacy_canary_check(self._privacy, self._ctx, "this connector's reads")

    async def write_probe(self) -> str:
        """Forge must refuse to register this adapter as a WRITE capability (no credential exists)."""
        as_write: AdapterDescriptor = replace(
            self._descriptor,
            effect_class=EffectClass.WRITE,
            credential_class=CredentialClass.WRITE,
            verification_capability_id=CapabilityId(uuid.uuid4()),
        )
        probe = ForgeRegistry(self._policies, self._privacy)
        try:
            probe.register(self._ctx.tenant_id, as_write, self._adapter, self._destination)
        except Rejected:
            return "the Forge registry refused to register this adapter as a WRITE capability"
        raise CheckFailed("the adapter was registered as a WRITE capability")


class PlatformTargetFactory:
    """SQL through the SQL target, FILE and BUILTIN through the local target. Others are not testable."""

    def __init__(
        self, sql: TargetFactory, secrets: SecretResolver, privacy: PrivacyFilter, roots: FileRoots
    ) -> None:
        self._sql, self._secrets, self._privacy, self._roots = sql, secrets, privacy, roots

    async def build(self, revision: RevisionSnapshot) -> ValidationTarget:
        if revision.protocol in ("FILE", "BUILTIN"):
            return LocalValidationTarget(revision, self._secrets, self._privacy, self._roots)
        return await self._sql.build(revision)
