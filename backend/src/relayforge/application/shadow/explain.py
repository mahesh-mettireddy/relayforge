"""AI-assisted shadow explanation (TASK-55). Pure: no I/O, no model call.

Pi may explain the verified unmatched set of a shadow comparison (TASK-27) and propose the next capability.
Only a verified report qualifies: its content digest must match, the baseline and the candidate must have read
the same snapshot, and the outcome must be conclusive (AGREEMENT or DISAGREEMENT). An INCONCLUSIVE report has
no verified set, so nothing is sent.

The unmatched set becomes advisory history items. The context engine then applies the privacy filter, the
token budget and the dependency vector to them like to any other history, and renders them as untrusted
data. The explanation is advisory evidence. It never changes the deterministic outcome, the reason codes or
the disagreements of the report (EVALUATION_SPEC principle 3: a model judge cannot override a deterministic
assertion).
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from dataclasses import dataclass, replace
from typing import Any

from relayforge.application.context.model import ContextSources, HistoryItem
from relayforge.application.shadow.model import Outcome
from relayforge.domain.proposal import Clarify, Finish, Proposal, ProposeAction, Replan

SHADOW_NOT_VERIFIED = "SHADOW_NOT_VERIFIED"
NOTHING_TO_EXPLAIN = "NOTHING_TO_EXPLAIN"
MAX_ITEMS = 200  # beyond this the set is summarized by count; the engine's history budget trims further

EXPLAIN_CONSTRAINT = (
    "task: explain the verified unmatched records listed in HISTORY (shadow comparison) and, if a read "
    "capability in the allowed list would resolve them, propose it with propose_action. Otherwise finish "
    "with the explanation as the summary. The explanation is advisory and changes no outcome."
)


class ShadowNotVerified(ValueError):
    """The report is not a verified comparison. The message is a code, never record content."""


@dataclass(frozen=True)
class UnmatchedSet:
    report_sha256: str
    outcome: str  # the deterministic outcome, carried through unchanged
    items: tuple[HistoryItem, ...]
    total: int


def _digest(content: Mapping[str, Any]) -> str:
    return hashlib.sha256(json.dumps(content, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def verified_unmatched(report: Mapping[str, Any]) -> UnmatchedSet:
    """The unmatched set of a verified report, as advisory history items. Raises ShadowNotVerified."""
    if not isinstance(report, Mapping) or report.get("kind") != "shadow_comparison":
        raise ShadowNotVerified("REPORT_INVALID")
    content = {k: v for k, v in report.items() if k not in ("content_sha256", "timing")}
    sha = report.get("content_sha256")
    if not isinstance(sha, str) or _digest(content) != sha:
        raise ShadowNotVerified("REPORT_DIGEST_MISMATCH")
    outcome = report.get("outcome")
    if outcome not in (Outcome.AGREEMENT.value, Outcome.DISAGREEMENT.value):
        raise ShadowNotVerified("REPORT_INCONCLUSIVE")
    snapshot = report.get("snapshot")
    if not isinstance(snapshot, Mapping) or snapshot.get("same_snapshot") is not True:
        raise ShadowNotVerified("SNAPSHOT_NOT_SAME")
    rows = report.get("disagreements")
    if not isinstance(rows, list):
        raise ShadowNotVerified("REPORT_INVALID")
    items = tuple(
        HistoryItem(
            ref=f"shadow:{sha[:16]}:{i}",
            text=json.dumps(
                {
                    "key": d.get("key"),
                    "reason": d.get("reason"),
                    "baseline": d.get("baseline"),
                    "candidate": d.get("candidate"),
                    "detail": d.get("detail", {}),
                },
                sort_keys=True,
                separators=(",", ":"),
                default=str,
            ),
        )
        for i, d in enumerate(rows[:MAX_ITEMS])
        if isinstance(d, Mapping)
    )
    return UnmatchedSet(sha, str(outcome), items, len(rows))


def with_unmatched(sources: ContextSources, unmatched: UnmatchedSet) -> ContextSources:
    """Adds the set as advisory history and the explanation task as a constraint. Nothing else changes."""
    note = []
    if unmatched.total > len(unmatched.items):
        note = [f"unmatched set: {len(unmatched.items)} of {unmatched.total} records listed"]
    return replace(
        sources,
        history=(*sources.history, *unmatched.items),
        constraints=(*sources.constraints, EXPLAIN_CONSTRAINT, *note),
    )


def explanation_of(p: Proposal) -> tuple[str, dict[str, Any] | None]:
    """The advisory text of a proposal and the next capability it names, if any."""
    if isinstance(p, ProposeAction):
        nxt = {"capability_id": str(p.capability_id), "capability_version": p.capability_version}
        return f"{p.justification}\n{p.desired_outcome}", nxt
    if isinstance(p, Finish):
        return p.summary, None
    if isinstance(p, Clarify):
        return p.question, None
    if isinstance(p, Replan):
        return p.reason, None
    raise ShadowNotVerified("PROPOSAL_UNKNOWN")
