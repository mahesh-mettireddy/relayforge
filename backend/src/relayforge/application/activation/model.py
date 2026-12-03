"""Activation manifest and dependency vector (EVALUATION_SPEC section 9, EVAL-22..24, STM-V-01..04). Pure.

The manifest is the 17-field canonical document of section 9.1. Its hash (DATA-HSH-03, domain `activation`)
changes when any bound revision, fingerprint, evidence reference, approver, expiry or the revocation epoch
changes. The dependency vector (DATA-HSH-02) lists one entry per bound object. Both are built by
`build_manifest`
from facts read from authoritative tables, and a vector missing a required kind is rejected, never defaulted.

OI-05: comparison is by hash, with `diff_manifest` naming the changed fields for the stale reason.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Any
from uuid import UUID

from relayforge.application.activation.errors import IncompleteDependencyVector
from relayforge.domain.hashing import (
    HASH_VERSION,
    DependencyEntry,
    activation_manifest_hash,
    canonical_timestamp,
    dependency_vector_hash,
    domain_hash,
)

# dependency_versions.dep_type values that every activation must bind (EVAL-22 fields 2 to 8).
REQUIRED_DEP_TYPES = ("CONTRACT", "CAPABILITY", "CONNECTOR", "MODEL_PROFILE", "PROMPT", "POLICY", "PRIVACY")
MANIFEST_FIELDS = (
    "tenant_id",
    "scope",
    "workflow_revision",
    "capabilities",
    "connectors",
    "model_profile",
    "prompt_version",
    "privacy_version",
    "policy_version",
    "dataset",
    "grader",
    "report",
    "business_invariants",
    "environment",
    "thresholds",
    "approver",
    "expires_at",
    "revocation_epoch",
)  # `tenant_id` and `scope` together are field 1 of the spec's list


@dataclass(frozen=True)
class DepRow:
    """One `dependency_versions` row as currently stored."""

    dep_type: str
    dep_id: UUID
    current_revision_no: int
    current_revision_id: UUID | None
    revocation_epoch: int
    state: str


@dataclass(frozen=True)
class Bound:
    """A bound object and the dependency entry that must exist for it. `facts` go into the manifest."""

    dep_type: str
    dep_id: UUID
    revision_no: int
    revision_id: UUID | None
    facts: Mapping[str, Any]


@dataclass(frozen=True)
class ContractFacts:
    revision_id: UUID
    contract_id: UUID
    revision_no: int
    state: str
    content_hash: str
    invariants_hash: str


@dataclass(frozen=True)
class EvidenceFacts:
    eval_run_id: UUID
    dataset_id: UUID
    dataset_name: str
    dataset_version_no: int
    dataset_hash: str
    grader_version: str
    grader_hash: str
    threshold_hash: str
    report_hash: str
    runtime_version: str


@dataclass(frozen=True)
class ActivationInputs:
    tenant_id: UUID
    contract: ContractFacts
    bound: tuple[Bound, ...]
    dep_rows: tuple[DepRow, ...]
    evidence: EvidenceFacts
    approver_principal_id: UUID
    expires_at: datetime
    mode: str = "live"


@dataclass(frozen=True)
class BuiltManifest:
    manifest: dict[str, Any]
    manifest_hash: bytes
    entries: tuple[DependencyEntry, ...]
    revocation_epoch: int
    vector_hash: bytes
    scope: dict[str, Any]
    scope_hash: bytes
    capability_ids: tuple[UUID, ...]

    def version_vector(self) -> dict[str, Any]:
        """The shape the context engine and the approval store already read: `entries` and
        `revocation_epoch`."""
        return {
            "entries": [
                {"dep_type": e.dep_type, "dep_id": e.dep_id, "revision_no": e.revision_no}
                for e in self.entries
            ],
            "revocation_epoch": self.revocation_epoch,
        }


def _check_vector(inputs: ActivationInputs) -> tuple[tuple[DependencyEntry, ...], int]:
    problems: list[str] = []
    for kind in REQUIRED_DEP_TYPES:
        if not any(b.dep_type == kind for b in inputs.bound):
            problems.append(f"{kind}:not_bound")
    by_key = {(r.dep_type, r.dep_id): r for r in inputs.dep_rows}
    entries: list[DependencyEntry] = []
    epochs: list[int] = []
    seen: dict[tuple[str, UUID], int] = {}
    for b in inputs.bound:
        if (b.dep_type, b.dep_id) in seen:
            if seen[(b.dep_type, b.dep_id)] != b.revision_no:
                problems.append(f"{b.dep_type}:{b.dep_id}:two_revisions_bound")
            continue
        seen[(b.dep_type, b.dep_id)] = b.revision_no
        row = by_key.get((b.dep_type, b.dep_id))
        tag = f"{b.dep_type}:{b.dep_id}"
        if row is None:
            problems.append(f"{tag}:no_dependency_version")
        elif row.state != "CURRENT":
            problems.append(f"{tag}:{row.state.lower()}")
        elif row.current_revision_no != b.revision_no or (
            row.current_revision_id is not None
            and b.revision_id is not None
            and row.current_revision_id != b.revision_id
        ):
            problems.append(f"{tag}:revision_differs")
        else:
            entries.append(DependencyEntry(b.dep_type, str(b.dep_id), b.revision_no))
            epochs.append(row.revocation_epoch)
    if problems:
        raise IncompleteDependencyVector(sorted(problems))
    return tuple(sorted(entries, key=lambda e: (e.dep_type, e.dep_id))), max(epochs)


def build_manifest(inputs: ActivationInputs) -> BuiltManifest:
    c = inputs.contract
    if c.state != "PUBLISHED":
        raise IncompleteDependencyVector(["CONTRACT:not_published"])
    entries, epoch = _check_vector(inputs)

    def of(kind: str) -> list[dict[str, Any]]:
        return sorted((dict(b.facts) for b in inputs.bound if b.dep_type == kind), key=lambda f: str(f["id"]))

    caps = of("CAPABILITY")
    model, prompt, policy, privacy = (of(k) for k in ("MODEL_PROFILE", "PROMPT", "POLICY", "PRIVACY"))
    if len(model) != 1 or len(prompt) != 1 or len(privacy) != 1 or len(policy) != 1:
        raise IncompleteDependencyVector(["exactly_one_model_prompt_policy_privacy_required"])
    cap_ids = tuple(sorted(UUID(str(f["id"])) for f in caps))
    ev = inputs.evidence
    scope = {
        "workflow_revision_id": str(c.revision_id),
        "capability_ids": [str(i) for i in cap_ids],
        "mode": inputs.mode,
    }
    manifest: dict[str, Any] = {
        "tenant_id": str(inputs.tenant_id),
        "scope": scope,
        "workflow_revision": {
            "id": str(c.revision_id),
            "contract_id": str(c.contract_id),
            "revision_no": c.revision_no,
            "content_hash": c.content_hash,
        },
        "capabilities": caps,
        "connectors": of("CONNECTOR"),
        "model_profile": model[0],
        "prompt_version": prompt[0],
        "privacy_version": privacy[0],
        "policy_version": policy[0],
        "dataset": {
            "id": str(ev.dataset_id),
            "name": ev.dataset_name,
            "version_no": ev.dataset_version_no,
            "content_hash": ev.dataset_hash,
        },
        "grader": {"version": ev.grader_version, "hash": ev.grader_hash},
        "report": {"eval_run_id": str(ev.eval_run_id), "report_hash": ev.report_hash},
        "business_invariants": {"hash": c.invariants_hash},
        "environment": {"runtime_version": ev.runtime_version},
        "thresholds": {"hash": ev.threshold_hash},
        "approver": {"principal_id": str(inputs.approver_principal_id)},
        "expires_at": canonical_timestamp(inputs.expires_at),
        "revocation_epoch": epoch,
    }
    return BuiltManifest(
        manifest=manifest,
        manifest_hash=activation_manifest_hash(manifest),
        entries=entries,
        revocation_epoch=epoch,
        vector_hash=dependency_vector_hash(entries, epoch),
        scope=scope,
        scope_hash=domain_hash("activation", {"hash_version": HASH_VERSION, "scope": scope}),
        capability_ids=cap_ids,
    )


def diff_manifest(stored: Mapping[str, Any], current: Mapping[str, Any]) -> list[str]:
    """Names of the manifest fields that differ. Used as the stale reason shown to the operator."""
    return [f for f in MANIFEST_FIELDS if stored.get(f) != current.get(f)]


def stored_manifest_hash_ok(manifest: Mapping[str, Any], stored_hash: bytes) -> bool:
    """The stored manifest document still hashes to the stored hash (tamper check)."""
    return activation_manifest_hash(dict(manifest)) == stored_hash


def vector_entries(doc: Mapping[str, Any]) -> tuple[DependencyEntry, ...]:
    return tuple(
        DependencyEntry(e["dep_type"], str(e["dep_id"]), int(e["revision_no"])) for e in doc["entries"]
    )


def affected_by(doc: Mapping[str, Any], dep_type: str, dep_id: UUID) -> bool:
    return any(e["dep_type"] == dep_type and str(e["dep_id"]) == str(dep_id) for e in doc["entries"])
