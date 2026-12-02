"""Inputs and outputs of the context engine (CONTEXT_ENGINE section 4). Framework-free dataclasses."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from uuid import UUID

CLASS_ORDER = {"PUBLIC": 0, "INTERNAL": 1, "CONFIDENTIAL": 2, "RESTRICTED": 3}

SECTION_INSTRUCTIONS = "TRUSTED_INSTRUCTIONS"
SECTION_TASK = "TASK_STATE"
SECTION_SCHEMAS = "TOOL_SCHEMAS"
SECTION_EVIDENCE = "EVIDENCE"
SECTION_HISTORY = "HISTORY"


@dataclass(frozen=True)
class ModelProfileInfo:
    profile_id: UUID
    fingerprint: bytes
    context_limit_tokens: int
    max_output_tokens: int
    tokenizer_strategy: str
    allowed_destination_class: str


@dataclass(frozen=True)
class FactSource:
    """A current, verified entity revision. The store returns only current revisions (stage 3)."""

    entity_id: UUID
    entity_type: str
    external_key: str
    revision_no: int
    classification: str
    value: Mapping[str, object]
    value_hash: bytes
    locator: str


@dataclass(frozen=True)
class CapabilitySource:
    capability_id: UUID
    key: str
    version: int
    descriptor: Mapping[str, object]
    descriptor_hash: bytes


@dataclass(frozen=True)
class HistoryItem:
    """Advisory history (a receipt or a summary). Never the only source of a mandatory fact."""

    ref: str
    text: str
    source_entities: tuple[tuple[UUID, int], ...] = ()


@dataclass(frozen=True)
class DependencyRef:
    dep_type: str
    dep_id: str
    revision_no: int
    revocation_epoch: int = 1


@dataclass(frozen=True)
class RetrievalDecision:
    method: str  # "explicit" or "fulltext"
    query: str | None
    shown: int
    total: int  # candidates before the cap
    note: str = ""


@dataclass(frozen=True)
class ContextSources:
    """Everything stage 1 and 2 loaded. Built by a ContextStore from authoritative state."""

    tenant_id: UUID
    run_id: UUID
    step_id: UUID
    run_control_revision: int
    goal: str
    goal_revision: int
    plan_revision_no: int
    prompt_version_id: UUID
    instructions: str
    profile: ModelProfileInfo
    facts: Sequence[FactSource]
    capabilities: Sequence[CapabilitySource]
    dependencies: Sequence[DependencyRef]
    history: Sequence[HistoryItem] = ()
    current_entity_revisions: Mapping[UUID, int] = field(default_factory=dict)
    constraints: Sequence[str] = ()
    field_allowlist: Mapping[str, Sequence[str]] = field(default_factory=dict)
    mandatory_entity_ids: frozenset[UUID] = frozenset()
    retrieval: Sequence[RetrievalDecision] = ()
    pre_omitted: Mapping[str, int] = field(default_factory=dict)  # counters from authorization filtering


@dataclass(frozen=True)
class Section:
    kind: str
    untrusted: bool
    text: str
    items: int
    estimated_tokens: int


@dataclass(frozen=True)
class ProvenanceRef:
    citation_id: str
    source_type: str
    source_id: str
    version: int
    content_hash: str
    locator: str


@dataclass(frozen=True)
class BuiltContext:
    tenant_id: UUID
    run_id: UUID
    step_id: UUID
    plan_revision_no: int
    run_control_revision: int
    profile: ModelProfileInfo
    prompt_version_id: UUID
    sections: tuple[Section, ...]
    allowed_capabilities: tuple[Mapping[str, object], ...]
    provenance: tuple[ProvenanceRef, ...]
    fact_revisions: tuple[Mapping[str, object], ...]
    selected_capability_ids: tuple[str, ...]
    dependency_vector: Mapping[str, object]
    dependency_vector_hash: bytes
    envelope_hash: bytes
    composition: Mapping[str, object]
    notes: tuple[Mapping[str, object], ...]
    token_budget: int
    estimated_input_tokens: int
    working_input_limit: int
    max_output_tokens: int
    destination_class: str
    sanitization: Mapping[str, int]
