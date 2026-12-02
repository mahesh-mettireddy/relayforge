"""Strict parsing of gateway proposals into domain types (TASK-26, AGENT_HARNESS 6, API_CONTRACTS 8).

Model output is untrusted. Every field is checked, unknown fields are rejected, nothing is coerced, and the
proposal must belong to the run, step and plan revision the request named. Synthetic values only.
"""

from typing import Any
from uuid import UUID, uuid4

import pytest

from relayforge.domain.proposal import (
    Clarify,
    EvidenceRef,
    Finish,
    ProposalInvalid,
    ProposeAction,
    Replan,
    parse_proposal,
)

RUN, STEP, CAP, ART = uuid4(), uuid4(), uuid4(), uuid4()
ALLOWED = {CAP: 2}


def base(kind: str, **body: Any) -> dict[str, Any]:
    return {
        "schema_version": 1, "kind": kind, "proposal_id": str(uuid4()), "run_id": str(RUN), "plan_revision": 3,
        "step_id": str(STEP), **body,
    }  # fmt: skip


def action(**over: Any) -> dict[str, Any]:
    doc = base(
        "propose_action", capability_id=str(CAP), capability_version=2, arguments={"id": "T-1"},
        expected_resource_revision=None, desired_outcome="read ticket T-1", justification="needed for the match",
        evidence_refs=[{"artifact_id": str(ART), "locator": "row 4", "revision": 1}],
    )  # fmt: skip
    doc.update(over)
    return doc


def parse(doc: object) -> object:
    return parse_proposal(doc, run_id=RUN, step_id=STEP, plan_revision=3, allowed_capabilities=ALLOWED)


def test_each_kind_parses_into_its_domain_type() -> None:
    p = parse(action())
    assert isinstance(p, ProposeAction) and p.capability_id == CAP and p.capability_version == 2
    assert p.evidence_refs == (EvidenceRef(ART, "row 4", 1),) and p.run_id == RUN and p.step_id == STEP
    c = parse(base("clarify", question="Which month?", options=["May", "June"], justification="ambiguous"))
    assert isinstance(c, Clarify) and c.options == ("May", "June")
    f = parse(base("finish", summary="done", claimed_outcomes=[{"assertion_id": "A1"}], evidence_refs=[]))
    assert isinstance(f, Finish) and f.claimed_outcomes == ("A1",)
    r = parse(base("replan", reason="new data", requested_changes=["split step"]))
    assert isinstance(r, Replan) and r.requested_changes == ("split step",)


@pytest.mark.parametrize(
    "doc",
    [
        action(extra="x"),  # additionalProperties false
        action(actor="admin"),  # a field the model may never set (AGENT_HARNESS 6.3) is invalid, not ignored
        action(run_id=str(uuid4())),  # another run
        action(step_id=str(uuid4())),
        action(plan_revision=2),  # an older plan revision is stale
        action(capability_id=str(uuid4())),  # not in the allowed set
        action(capability_version=1),  # not the allowed version
        action(capability_version=True),  # bool is not an int
        action(capability_id=str(CAP).upper()),  # non-canonical UUID
        action(arguments=[1]),
        action(arguments={f"k{i}": i for i in range(51)}),
        action(desired_outcome=""),
        action(justification="x" * 1001),
        action(evidence_refs=[{"artifact_id": str(ART), "secret": 1}]),
        action(evidence_refs=[{"artifact_id": str(ART), "revision": 0}]),
        {**action(), "schema_version": 2},
        {k: v for k, v in action().items() if k != "justification"},
        base("finish", summary="done", claimed_outcomes=["A1"], evidence_refs=[]),
        base("clarify", question="q", options=["o"] * 11, justification="j"),
        base("execute", command="rm -rf /"),
        [],
        "finish",
    ],
)
def test_anything_outside_the_schema_is_rejected(doc: object) -> None:
    with pytest.raises(ProposalInvalid):
        parse(doc)


def test_the_error_names_the_field_never_the_value() -> None:
    with pytest.raises(ProposalInvalid) as e:
        parse(action(desired_outcome="leak-me-" + "x" * 2000))
    assert "leak-me" not in str(e.value)


def test_no_allowed_capability_means_no_action_can_parse() -> None:
    with pytest.raises(ProposalInvalid):
        parse_proposal(action(), run_id=RUN, step_id=STEP, plan_revision=3, allowed_capabilities={})
    assert isinstance(UUID(str(CAP)), UUID)
