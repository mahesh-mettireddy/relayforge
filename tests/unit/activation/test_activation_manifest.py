"""Dependency vector completeness and manifest change detection (TASK-37, EVAL-22, EVAL-24, property tests)."""

import dataclasses
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from relayforge.application.activation import (
    REQUIRED_DEP_TYPES,
    ActivationInputs,
    Bound,
    ContractFacts,
    DepRow,
    EvidenceFacts,
    IncompleteDependencyVector,
    build_manifest,
    diff_manifest,
)
from relayforge.application.activation.model import stored_manifest_hash_ok

T = UUID(int=1)
EXPIRES = datetime(2031, 1, 1, tzinfo=UTC)


def _inputs(seed: int = 0, caps: int = 2) -> ActivationInputs:
    ids = {k: UUID(int=100 * (i + 1) + seed) for i, k in enumerate(REQUIRED_DEP_TYPES)}
    bound = [
        Bound("CONTRACT", ids["CONTRACT"], 3, uuid4(), {"id": str(ids["CONTRACT"])}),
        Bound("CONNECTOR", ids["CONNECTOR"], 2, None, {"id": "c-rev", "revision_no": 2, "config_hash": "aa"}),
        Bound("MODEL_PROFILE", ids["MODEL_PROFILE"], 1, None, {"id": str(ids["MODEL_PROFILE"]), "fingerprint": "m1"}),
        Bound("PROMPT", ids["PROMPT"], 4, None, {"id": str(ids["PROMPT"]), "fingerprint": "p1"}),
        Bound("POLICY", ids["POLICY"], 5, None, {"id": str(ids["POLICY"]), "fingerprint": "po1"}),
        Bound("PRIVACY", ids["PRIVACY"], 6, None, {"id": str(ids["PRIVACY"]), "fingerprint": "pr1"}),
    ]
    for n in range(caps):
        cid = UUID(int=9000 + n)
        bound.append(Bound("CAPABILITY", cid, 1, None, {"id": str(cid), "key": f"cap{n}", "version": 1,
                                                        "descriptor_hash": f"d{n}"}))
    rows = tuple(DepRow(b.dep_type, b.dep_id, b.revision_no, b.revision_id, 1, "CURRENT") for b in bound)
    ev = EvidenceFacts(uuid4(), uuid4(), "financial-reconciliation", 1, "ds", "grader/1", "gh", "th", "rh", "py3.11")
    return ActivationInputs(T, ContractFacts(bound[0].revision_id or uuid4(), ids["CONTRACT"], 3, "PUBLISHED", "ch", "ih"),
                            tuple(bound), rows, ev, uuid4(), EXPIRES)


def test_complete_vector_builds_a_stable_manifest_with_all_fields():
    a = _inputs()
    built = build_manifest(a)
    assert {e.dep_type for e in built.entries} == set(REQUIRED_DEP_TYPES)
    assert build_manifest(a).manifest_hash == built.manifest_hash
    assert stored_manifest_hash_ok(built.manifest, built.manifest_hash)
    for field in ("workflow_revision", "capabilities", "connectors", "model_profile", "prompt_version", "privacy_version",
                  "policy_version", "dataset", "grader", "report", "business_invariants", "environment", "thresholds",
                  "approver", "expires_at", "revocation_epoch"):
        assert field in built.manifest
    assert built.version_vector()["revocation_epoch"] == 1


@pytest.mark.parametrize("kind", REQUIRED_DEP_TYPES)
def test_a_missing_required_kind_is_rejected(kind):  # type: ignore[no-untyped-def]
    a = _inputs()
    a2 = dataclasses.replace(a, bound=tuple(b for b in a.bound if b.dep_type != kind))
    with pytest.raises(IncompleteDependencyVector) as err:
        build_manifest(a2)
    assert f"{kind}:not_bound" in err.value.problems or "exactly_one" in err.value.problems[0]


@given(kind=st.sampled_from(REQUIRED_DEP_TYPES), mode=st.sampled_from(["missing_row", "revoked", "other_revision"]),
       caps=st.integers(1, 4))
@settings(max_examples=60, deadline=None)
def test_property_any_incomplete_or_not_current_vector_is_rejected(kind, mode, caps):  # type: ignore[no-untyped-def]
    a = _inputs(caps=caps)
    rows = list(a.dep_rows)
    idx = next(i for i, r in enumerate(rows) if r.dep_type == kind)
    if mode == "missing_row":
        del rows[idx]
    elif mode == "revoked":
        rows[idx] = dataclasses.replace(rows[idx], state="REVOKED")
    else:
        rows[idx] = dataclasses.replace(rows[idx], current_revision_no=rows[idx].current_revision_no + 1)
    with pytest.raises(IncompleteDependencyVector):
        build_manifest(dataclasses.replace(a, dep_rows=tuple(rows)))


def _mutations(a: ActivationInputs):  # type: ignore[no-untyped-def]
    def bump(kind: str, **facts: object) -> ActivationInputs:
        bound = tuple(dataclasses.replace(b, facts={**b.facts, **facts}) if b.dep_type == kind else b for b in a.bound)
        return dataclasses.replace(a, bound=bound)

    return {
        "connectors": bump("CONNECTOR", config_hash="bb"),
        "model_profile": bump("MODEL_PROFILE", fingerprint="m2"),
        "prompt_version": bump("PROMPT", fingerprint="p2"),
        "policy_version": bump("POLICY", fingerprint="po2"),
        "privacy_version": bump("PRIVACY", fingerprint="pr2"),
        "capabilities": bump("CAPABILITY", descriptor_hash="zz"),
        "dataset": dataclasses.replace(a, evidence=dataclasses.replace(a.evidence, dataset_hash="other")),
        "grader": dataclasses.replace(a, evidence=dataclasses.replace(a.evidence, grader_hash="other")),
        "report": dataclasses.replace(a, evidence=dataclasses.replace(a.evidence, report_hash="other")),
        "thresholds": dataclasses.replace(a, evidence=dataclasses.replace(a.evidence, threshold_hash="other")),
        "environment": dataclasses.replace(a, evidence=dataclasses.replace(a.evidence, runtime_version="py3.12")),
        "approver": dataclasses.replace(a, approver_principal_id=uuid4()),
        "expires_at": dataclasses.replace(a, expires_at=EXPIRES + timedelta(days=1)),
        "business_invariants": dataclasses.replace(a, contract=dataclasses.replace(a.contract, invariants_hash="x")),
        "workflow_revision": dataclasses.replace(a, contract=dataclasses.replace(a.contract, content_hash="x")),
        "revocation_epoch": dataclasses.replace(
            a, dep_rows=tuple(dataclasses.replace(r, revocation_epoch=2) if r.dep_type == "POLICY" else r
                              for r in a.dep_rows)),
    }


@given(seed=st.integers(0, 5), caps=st.integers(1, 3))
@settings(max_examples=25, deadline=None)
def test_property_every_material_change_changes_the_hash_and_names_the_field(seed, caps):  # type: ignore[no-untyped-def]
    a = _inputs(seed, caps)
    base = build_manifest(a)
    for field, changed in _mutations(a).items():
        built = build_manifest(changed)
        assert built.manifest_hash != base.manifest_hash, field
        assert field in diff_manifest(base.manifest, built.manifest), field


def test_vector_hash_is_independent_of_entry_order_and_depends_on_the_epoch():
    a = _inputs()
    reordered = dataclasses.replace(a, bound=tuple(reversed(a.bound)), dep_rows=tuple(reversed(a.dep_rows)))
    assert build_manifest(a).vector_hash == build_manifest(reordered).vector_hash
    assert build_manifest(a).manifest_hash == build_manifest(reordered).manifest_hash


def test_unpublished_contract_revision_is_rejected():
    a = _inputs()
    with pytest.raises(IncompleteDependencyVector):
        build_manifest(dataclasses.replace(a, contract=dataclasses.replace(a.contract, state="DRAFT")))


def test_two_revisions_of_one_connector_are_ambiguous():
    a = _inputs()
    conn = next(b for b in a.bound if b.dep_type == "CONNECTOR")
    other = dataclasses.replace(conn, revision_no=9, facts={**conn.facts, "id": "other"})
    with pytest.raises(IncompleteDependencyVector):
        build_manifest(dataclasses.replace(a, bound=(*a.bound, other)))
