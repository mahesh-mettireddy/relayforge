"""Structured model proposals (API_CONTRACTS section 8). Data, never authority (INV-01)."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import Any
from uuid import UUID


class ProposalKind(StrEnum):
    PROPOSE_ACTION = "propose_action"
    CLARIFY = "clarify"
    FINISH = "finish"
    REPLAN = "replan"


@dataclass(frozen=True)
class ProposalBase:
    proposal_id: UUID
    run_id: UUID
    plan_revision: int
    step_id: UUID


@dataclass(frozen=True)
class ProposeAction(ProposalBase):
    capability_id: UUID
    capability_version: int
    arguments: Mapping[str, Any]
    expected_resource_revision: str | None
    desired_outcome: str
    justification: str
    evidence_refs: Sequence[str]
    kind: ProposalKind = ProposalKind.PROPOSE_ACTION


@dataclass(frozen=True)
class Clarify(ProposalBase):
    question: str
    options: Sequence[str]
    justification: str
    kind: ProposalKind = ProposalKind.CLARIFY


@dataclass(frozen=True)
class Finish(ProposalBase):
    summary: str
    claimed_outcomes: Sequence[str]
    evidence_refs: Sequence[str]
    kind: ProposalKind = ProposalKind.FINISH


@dataclass(frozen=True)
class Replan(ProposalBase):
    reason: str
    requested_changes: Sequence[str]
    kind: ProposalKind = ProposalKind.REPLAN


Proposal = ProposeAction | Clarify | Finish | Replan
