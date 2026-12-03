"""Connector validation (LLD STM-C-03, STM-C-05; FRD RF-01, RF-03). Pure orchestration of checks, no I/O
of its own.

A `ValidationTarget` exercises one connector revision against the real system, with the revision's
`read_secret_ref` only. `run_validation` turns the observations into a report:

- every required check that ran green is recorded as passed;
- a check that ran and failed is recorded as failed, outcome FAILED;
- a check that could not run (target unreachable, unsupported, harness error) is listed in `not_tested`,
outcome
  INCONCLUSIVE. It is never counted as passed;
- the outcome is PASSED only when every required check ran green.

`shadow_ready_decision` is the evidence rule of STM-C-05: SHADOW_READY needs the authentication, least
privilege,
side effect and read-only surface checks to be green in a PASSED report. Error messages and details
never carry
secret values or row data: targets report codes and counts.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Protocol
from uuid import UUID

from relayforge.application.ports.types import ValidationCheck, ValidationReport
from relayforge.domain.descriptor import AdapterDescriptor
from relayforge.domain.ids import TenantId
from relayforge.domain.values import CredentialClass, EffectClass

CONNECTIVITY = "connectivity"
AUTHENTICATION = "authentication"
SCHEMA = "schema"
LEAST_PRIVILEGE = "least_privilege"
TIMEOUT = "timeout"
INVALID_INPUT = "invalid_input"
PRIVACY_FILTERING = "privacy_filtering"
SIDE_EFFECTS = "side_effects"
DOCUMENTED_LIMITS = "documented_limits"
READ_ONLY_SURFACE = "read_only_surface"

# STM-C-03 lists receipt verification too. It needs a write capability, which stays unregistered until the L2
# gate (ADR-22), so it is reported under not_tested and is not a required check of a read connector.
REQUIRED_CHECKS: tuple[str, ...] = (
    READ_ONLY_SURFACE,
    CONNECTIVITY,
    AUTHENTICATION,
    SCHEMA,
    INVALID_INPUT,
    TIMEOUT,
    DOCUMENTED_LIMITS,
    PRIVACY_FILTERING,
    LEAST_PRIVILEGE,
    SIDE_EFFECTS,
)
SHADOW_READY_CHECKS: tuple[str, ...] = (AUTHENTICATION, LEAST_PRIVILEGE, SIDE_EFFECTS, READ_ONLY_SURFACE)

# Protocols that run in the worker's own process and use no credential. Their revisions declare provider none.
CREDENTIAL_FREE_PROTOCOLS: tuple[str, ...] = ("BUILTIN", "FILE")

PASSED = "PASSED"
FAILED = "FAILED"
INCONCLUSIVE = "INCONCLUSIVE"

STATIC_NOT_TESTED: tuple[str, ...] = (
    "receipt_verification: no write capability is registered at L1 (ADR-22)",
    "write_capabilities: declared write capabilities are neither registered nor exercised",
)


class CheckFailed(Exception):
    """The check ran and the system under test behaved wrongly. The message is a safe, short code or
    sentence."""


class CheckNotRun(Exception):
    """The check could not run (precondition missing, target limitation). Never counted as passed."""


@dataclass(frozen=True)
class Sample:
    """Rows of one authenticated read through the full Forge pipeline (policy, input validation, privacy
    filter)."""

    rows: Sequence[Mapping[str, Any]]
    expected_fields: Sequence[str]


@dataclass(frozen=True)
class CapabilityRow:
    capability_id: UUID
    key: str
    version: int
    effect_class: str
    credential_class: str


@dataclass(frozen=True)
class RevisionSnapshot:
    """Stored state of one connector revision. Holds secret references, never secret values."""

    tenant_id: TenantId
    revision_id: UUID
    connector_id: UUID
    requested_by: UUID  # principal that requested the validation (validation_reports.requested_by)
    report_id: UUID
    protocol: str
    lifecycle_state: str
    manifest: Mapping[str, Any]
    config_hash: bytes
    read_secret_ref: Mapping[str, Any]
    write_secret_ref: Mapping[str, Any] | None
    capabilities: Sequence[CapabilityRow]


class ValidationTarget(Protocol):
    """One connector revision, wired to the real system with the read credential only.

    Every method returns a short detail string on success, raises `CheckFailed` when the system behaved
    wrongly
    and `CheckNotRun` when the check cannot be performed.
    """

    @property
    def descriptors(self) -> Sequence[AdapterDescriptor]: ...

    async def connectivity(self) -> str: ...
    async def sample(self) -> Sample: ...
    async def invalid_input(self) -> str: ...
    async def timeout(self) -> str: ...
    async def row_limit(self) -> str: ...
    async def privacy_canary(self) -> str: ...
    async def write_probe(self) -> str: ...


class TargetFactory(Protocol):
    async def build(self, revision: RevisionSnapshot) -> ValidationTarget:
        """Raise `CheckNotRun` when the protocol or manifest is not supported."""
        ...


def _read_only_surface(target: ValidationTarget, rev: RevisionSnapshot) -> str:
    descs = list(target.descriptors)
    if not descs:
        raise CheckNotRun("no read capability is registered")
    for d in descs:
        if d.effect_class is not EffectClass.READ or d.credential_class is not CredentialClass.READ:
            raise CheckFailed(
                f"capability {d.capability_key} is not a READ capability with the READ credential"
            )
    if rev.write_secret_ref is not None and dict(rev.write_secret_ref) == dict(rev.read_secret_ref):
        raise CheckFailed("read_secret_ref and write_secret_ref are the same reference")
    provider = (rev.read_secret_ref or {}).get("provider")
    if rev.protocol in CREDENTIAL_FREE_PROTOCOLS:  # platform code and local files hold no credential
        if provider != "none":
            raise CheckFailed(f"a {rev.protocol} connector must declare read_secret_ref provider none")
    elif not rev.read_secret_ref or provider in (None, "none"):
        raise CheckFailed("read_secret_ref is missing")
    return (
        f"{len(descs)} read capability descriptor(s), the read reference is distinct from the write reference"
    )


def _documented_limits(target: ValidationTarget) -> str:
    for d in target.descriptors:
        if not d.egress_requirements:
            raise CheckFailed(f"capability {d.capability_key} documents no egress requirement")
        if "max_attempts" not in d.retry_policy:
            raise CheckFailed(f"capability {d.capability_key} documents no retry limit")
    return "timeout, concurrency, retry and egress limits are declared"


def _schema(sample: Sample) -> str:
    if not sample.rows:
        raise CheckNotRun("the sample query returned no rows, so the schema could not be observed")
    missing = sorted({f for row in sample.rows for f in sample.expected_fields if f not in row})
    if missing:
        raise CheckFailed("fields missing from the response: " + ", ".join(missing))
    if not sample.expected_fields:
        raise CheckNotRun("the manifest declares no expected fields")
    return f"{len(sample.rows)} row(s) carry the {len(sample.expected_fields)} expected field(s)"


async def run_validation(target: ValidationTarget, rev: RevisionSnapshot) -> ValidationReport:
    checks: list[ValidationCheck] = []
    not_tested: list[str] = list(STATIC_NOT_TESTED)
    ran: dict[str, bool] = {}

    def green(name: str, detail: str) -> None:
        checks.append(ValidationCheck(name, True, detail))
        ran[name] = True

    def red(name: str, detail: str) -> None:
        checks.append(ValidationCheck(name, False, detail))
        ran[name] = False

    def skipped(name: str, reason: str) -> None:
        not_tested.append(f"{name}: {reason}")

    async def attempt(name: str, call: Any) -> Any:
        """Run one check. Returns the call result, or None when it failed or did not run."""
        try:
            result = await call()
        except CheckFailed as exc:
            red(name, str(exc))
        except CheckNotRun as exc:
            skipped(name, str(exc))
        except Exception as exc:  # harness or transport problem: the system was not observed
            skipped(name, f"check could not run ({type(exc).__name__})")
        else:
            green(name, result if isinstance(result, str) else f"{name} observed")
            return result
        return None

    async def sync(name: str, fn: Any) -> Any:
        async def _c() -> Any:
            return fn()

        return await attempt(name, _c)

    await sync(READ_ONLY_SURFACE, lambda: _read_only_surface(target, rev))
    reachable = await attempt(CONNECTIVITY, target.connectivity) is not None
    first: Sample | None = None
    if not reachable:
        for name in (
            AUTHENTICATION,
            SCHEMA,
            INVALID_INPUT,
            TIMEOUT,
            DOCUMENTED_LIMITS,
            PRIVACY_FILTERING,
            LEAST_PRIVILEGE,
            SIDE_EFFECTS,
        ):
            skipped(name, "connectivity check did not pass")
    else:
        first = None

        async def _auth() -> str:
            nonlocal first
            first = await target.sample()
            return f"authenticated read with the read credential returned {len(first.rows)} row(s)"

        await attempt(AUTHENTICATION, _auth)
        if first is None:
            skipped(SCHEMA, "no authenticated sample")
        else:
            sample = first
            await sync(SCHEMA, lambda: _schema(sample))
        await attempt(INVALID_INPUT, target.invalid_input)
        await attempt(TIMEOUT, target.timeout)

        async def _limits() -> str:
            base = _documented_limits(target)
            return base + "; " + await target.row_limit()

        await attempt(DOCUMENTED_LIMITS, _limits)
        await attempt(PRIVACY_FILTERING, target.privacy_canary)
        probe = {"state": "not_run"}

        async def _probe() -> str:
            try:
                detail = await target.write_probe()
            except CheckFailed:
                probe["state"] = "accepted"
                raise
            probe["state"] = "rejected"
            return detail

        await attempt(LEAST_PRIVILEGE, _probe)

        async def _side_effects() -> str:
            if first is None:
                raise CheckNotRun("no baseline sample to compare with")
            if probe["state"] == "not_run":
                raise CheckNotRun("the write probe did not run")
            if probe["state"] == "accepted":
                raise CheckFailed("the write probe was not rejected, so the target state is not trusted")
            again = await target.sample()
            if [dict(r) for r in again.rows] != [dict(r) for r in first.rows]:
                raise CheckFailed("the sample changed after the write probe")
            return "the sample is identical before and after the rejected write probe"

        await attempt(SIDE_EFFECTS, _side_effects)

    # Preserve the order of REQUIRED_CHECKS for a stable report. A check that did not run has no entry.
    order = {n: i for i, n in enumerate(REQUIRED_CHECKS)}
    checks.sort(key=lambda c: order.get(c.name, len(order)))
    missing = [n for n in REQUIRED_CHECKS if n not in ran]
    if any(v is False for v in ran.values()):
        outcome = FAILED
    elif missing:
        outcome = INCONCLUSIVE
    else:
        outcome = PASSED
    return ValidationReport(outcome=outcome, checks=checks, not_tested=not_tested)


@dataclass(frozen=True)
class ShadowDecision:
    ready: bool
    reasons: tuple[str, ...]


def shadow_ready_decision(report: ValidationReport) -> ShadowDecision:
    """STM-C-05: SHADOW_READY only when the report PASSED and each evidence check ran green."""
    reasons: list[str] = []
    if report.outcome != PASSED:
        reasons.append(f"report outcome is {report.outcome}")
    by_name = {c.name: c for c in report.checks}
    for name in SHADOW_READY_CHECKS:
        c = by_name.get(name)
        if c is None:
            reasons.append(f"{name} did not run")
        elif not c.passed:
            reasons.append(f"{name} failed")
    return ShadowDecision(ready=not reasons, reasons=tuple(reasons))
