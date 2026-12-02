"""Verified unmatched set for the AI-assisted shadow explanation (TASK-55). Pure, synthetic data only."""

from datetime import UTC, datetime
from uuid import uuid4

import pytest

from relayforge.application.context.model import ContextSources, ModelProfileInfo
from relayforge.application.shadow.explain import (
    EXPLAIN_CONSTRAINT,
    MAX_ITEMS,
    ShadowNotVerified,
    explanation_of,
    verified_unmatched,
    with_unmatched,
)
from relayforge.application.shadow.model import Disagreement, Outcome, ShadowReport, SnapshotCheck, Timing
from relayforge.domain.proposal import Finish, ProposeAction


def report(outcome: Outcome = Outcome.DISAGREEMENT, same: bool = True, n: int = 2) -> dict:
    now = datetime(2026, 1, 1, tzinfo=UTC)
    snap = SnapshotCheck("a" * 64, "b" * 64, "a" * 64, "b" * 64, "c" * 64, "c" * 64, same)
    rows = tuple(Disagreement(f"TR-{i}", "KEY_ONLY_IN_BASELINE", "unmatched", "matched", {"amount": "10.00"}) for i in range(n))
    return ShadowReport(outcome, (), snap, {"unmatched": n}, {"unmatched": 0}, "d" * 64, n, 0, rows, 0, Timing(now, now)).to_dict()


def test_a_verified_report_gives_one_advisory_item_per_unmatched_record() -> None:
    u = verified_unmatched(report())
    assert u.outcome == "DISAGREEMENT" and u.total == 2 and len(u.items) == 2
    assert all(i.source_entities == () for i in u.items)  # advisory, never a source of a mandatory fact
    assert '"key":"TR-0"' in u.items[0].text and u.items[0].ref.startswith(f"shadow:{u.report_sha256[:16]}")


@pytest.mark.parametrize(
    ("doc", "code"),
    [
        (report(Outcome.INCONCLUSIVE), "REPORT_INCONCLUSIVE"),
        (report(same=False), "SNAPSHOT_NOT_SAME"),
        ({**report(), "outcome": "AGREEMENT"}, "REPORT_DIGEST_MISMATCH"),  # an edited report is not verified
        ({**report(), "disagreements": []}, "REPORT_DIGEST_MISMATCH"),
        ({**report(), "kind": "other"}, "REPORT_INVALID"),
        ([], "REPORT_INVALID"),
    ],
)
def test_anything_but_a_verified_conclusive_report_is_refused(doc: object, code: str) -> None:
    with pytest.raises(ShadowNotVerified) as e:
        verified_unmatched(doc)  # type: ignore[arg-type]
    assert str(e.value) == code


def test_a_large_set_is_listed_up_to_the_cap_and_says_so() -> None:
    u = verified_unmatched(report(n=MAX_ITEMS + 5))
    assert (len(u.items), u.total) == (MAX_ITEMS, MAX_ITEMS + 5)
    profile = ModelProfileInfo(uuid4(), b"\x00" * 32, 8192, 1024, "RF_UTF8_BYTES_DIV3_V1", "CONFIDENTIAL")
    s = ContextSources(uuid4(), uuid4(), uuid4(), 1, "goal", 1, 1, uuid4(), "i", profile, [], [], [], constraints=["c"])
    out = with_unmatched(s, u)
    assert len(out.history) == MAX_ITEMS and list(out.constraints)[:2] == ["c", EXPLAIN_CONSTRAINT]
    assert f"{MAX_ITEMS} of {MAX_ITEMS + 5}" in list(out.constraints)[2]
    assert (out.facts, out.capabilities, out.goal) == (s.facts, s.capabilities, s.goal)


def test_the_explanation_comes_from_the_proposal_and_names_the_next_capability() -> None:
    cap = uuid4()
    a = ProposeAction(uuid4(), uuid4(), 1, uuid4(), capability_id=cap, capability_version=2, arguments={},
                      expected_resource_revision=None, desired_outcome="read the bank file", justification="TR-0 has no ledger row",
                      evidence_refs=())  # fmt: skip
    assert explanation_of(a) == ("TR-0 has no ledger row\nread the bank file", {"capability_id": str(cap), "capability_version": 2})
    f = Finish(uuid4(), uuid4(), 1, uuid4(), summary="timing difference", claimed_outcomes=(), evidence_refs=())
    assert explanation_of(f) == ("timing difference", None)
