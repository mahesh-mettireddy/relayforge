"""Structured model proposals (API_CONTRACTS section 8). Data, never authority (INV-01)."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import Any, NoReturn
from uuid import UUID


class ProposalKind(StrEnum):
    PROPOSE_ACTION = "propose_action"
    CLARIFY = "clarify"
    FINISH = "finish"
    REPLAN = "replan"


@dataclass(frozen=True)
class EvidenceRef:
    artifact_id: UUID
    locator: str | None = None
    revision: int | None = None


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
    evidence_refs: Sequence[EvidenceRef]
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
    evidence_refs: Sequence[EvidenceRef]
    kind: ProposalKind = ProposalKind.FINISH


@dataclass(frozen=True)
class Replan(ProposalBase):
    reason: str
    requested_changes: Sequence[str]
    kind: ProposalKind = ProposalKind.REPLAN


Proposal = ProposeAction | Clarify | Finish | Replan


class ProposalInvalid(ValueError):
    """Not a valid proposal. The message names the field, never the value (model output is untrusted)."""


def _bad(where: str) -> NoReturn:
    raise ProposalInvalid(f"{where}: invalid")


def _obj(
    v: object, required: frozenset[str], where: str, optional: frozenset[str] = frozenset()
) -> dict[str, Any]:
    if not isinstance(v, dict) or not all(isinstance(k, str) for k in v):
        _bad(where)
    keys = set(v)
    if not required <= keys or not keys <= required | optional:
        _bad(where)
    return v


def _text(v: object, low: int, high: int, where: str) -> str:
    if not isinstance(v, str) or not low <= len(v) <= high:
        _bad(where)
    return v


def _int(v: object, low: int, where: str) -> int:
    if not isinstance(v, int) or isinstance(v, bool) or v < low:
        _bad(where)
    return v


def _uuid(v: object, where: str) -> UUID:
    if not isinstance(v, str):
        _bad(where)
    try:
        u = UUID(v)
    except ValueError:
        _bad(where)
    if str(u) != v:  # canonical lower-case hyphenated form only
        _bad(where)
    return u


def _list(v: object, high: int, where: str) -> list[Any]:
    if not isinstance(v, list) or len(v) > high:
        _bad(where)
    return v


def _evidence(v: object) -> tuple[EvidenceRef, ...]:
    out = []
    for item in _list(v, 20, "evidence_refs"):
        o = _obj(item, frozenset({"artifact_id"}), "evidence_ref", frozenset({"locator", "revision"}))
        loc, rev = o.get("locator"), o.get("revision")
        out.append(
            EvidenceRef(
                _uuid(o["artifact_id"], "artifact_id"),
                None if loc is None else _text(loc, 0, 200, "locator"),
                None if rev is None else _int(rev, 1, "revision"),
            )
        )
    return tuple(out)


_COMMON = frozenset({"schema_version", "kind", "proposal_id", "run_id", "plan_revision", "step_id"})


def parse_proposal(
    doc: object,
    *,
    run_id: UUID,
    step_id: UUID,
    plan_revision: int,
    allowed_capabilities: Mapping[UUID, int],
) -> Proposal:
    """Strictly parse a gateway proposal into a domain type (API_CONTRACTS 8, AGENT_HARNESS 6).

    The trusted side is the authority: unknown fields, wrong types, out-of-range values, another run, step or
    plan revision, and a capability or version outside `allowed_capabilities` are all rejected. Nothing is
    defaulted or coerced. A parsed proposal is still only a candidate: policy, privacy, budget and approval
    run after this.
    """
    if not isinstance(doc, dict):
        _bad("proposal")
    kind = doc.get("kind")
    base_ok = doc.get("schema_version") == 1 and type(doc.get("schema_version")) is int
    if not base_ok:
        _bad("schema_version")
    fields: dict[str, frozenset[str]] = {
        "propose_action": frozenset(
            {
                "capability_id",
                "capability_version",
                "arguments",
                "expected_resource_revision",
                "desired_outcome",
                "justification",
                "evidence_refs",
            }
        ),
        "clarify": frozenset({"question", "options", "justification"}),
        "finish": frozenset({"summary", "claimed_outcomes", "evidence_refs"}),
        "replan": frozenset({"reason", "requested_changes"}),
    }
    if not isinstance(kind, str) or kind not in fields:
        _bad("kind")
    o = _obj(doc, _COMMON | fields[kind], "proposal")
    pid = _uuid(o["proposal_id"], "proposal_id")
    if (
        _uuid(o["run_id"], "run_id"),
        _uuid(o["step_id"], "step_id"),
        _int(o["plan_revision"], 1, "plan_revision"),
    ) != (
        run_id,
        step_id,
        plan_revision,
    ):
        _bad("correlation")
    if kind == "propose_action":
        cap = _uuid(o["capability_id"], "capability_id")
        ver = _int(o["capability_version"], 1, "capability_version")
        if allowed_capabilities.get(cap) != ver:
            _bad("capability")
        args = o["arguments"]
        if not isinstance(args, dict) or len(args) > 50 or not all(isinstance(k, str) for k in args):
            _bad("arguments")
        rev = o["expected_resource_revision"]
        return ProposeAction(
            pid,
            run_id,
            plan_revision,
            step_id,
            capability_id=cap,
            capability_version=ver,
            arguments=args,
            expected_resource_revision=None
            if rev is None
            else _text(rev, 0, 200, "expected_resource_revision"),
            desired_outcome=_text(o["desired_outcome"], 1, 1000, "desired_outcome"),
            justification=_text(o["justification"], 1, 1000, "justification"),
            evidence_refs=_evidence(o["evidence_refs"]),
        )
    if kind == "clarify":
        return Clarify(
            pid,
            run_id,
            plan_revision,
            step_id,
            question=_text(o["question"], 1, 1000, "question"),
            options=tuple(_text(x, 1, 200, "option") for x in _list(o["options"], 10, "options")),
            justification=_text(o["justification"], 1, 1000, "justification"),
        )
    if kind == "finish":
        outcomes = tuple(
            _text(
                _obj(x, frozenset({"assertion_id"}), "claimed_outcome")["assertion_id"],
                1,
                100,
                "assertion_id",
            )
            for x in _list(o["claimed_outcomes"], 50, "claimed_outcomes")
        )
        return Finish(
            pid,
            run_id,
            plan_revision,
            step_id,
            summary=_text(o["summary"], 1, 2000, "summary"),
            claimed_outcomes=outcomes,
            evidence_refs=_evidence(o["evidence_refs"]),
        )
    return Replan(
        pid,
        run_id,
        plan_revision,
        step_id,
        reason=_text(o["reason"], 1, 1000, "reason"),
        requested_changes=tuple(
            _text(x, 1, 300, "requested_change")
            for x in _list(o["requested_changes"], 10, "requested_changes")
        ),
    )
