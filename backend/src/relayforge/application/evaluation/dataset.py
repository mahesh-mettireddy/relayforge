"""Dataset parsing and content hash (EVALUATION_SPEC section 3, EVAL-02, EVAL-03). Pure, no file or
database access.

A dataset version is immutable. Its content hash covers the manifest metadata, every case with its expected
result, so changing any byte gives a new version (EVAL-03). The threshold file is not part of it: the
declaration binds the threshold hash and the dataset hash side by side (EVAL-12).
"""

from __future__ import annotations

import hashlib
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from relayforge.application.evaluation.model import (
    EXECUTOR_EXTERNAL,
    EXECUTOR_SHADOW,
    SPLITS,
    CaseSpec,
    OutcomeClass,
)
from relayforge.application.evaluation.verdict import threshold_hash, validate_threshold_schema
from relayforge.domain.hashing import canonical_json

DESIGNATIONS = ("SYNTHETIC", "PUBLIC", "SANITIZED_FEEDBACK")


class DatasetError(ValueError):
    """The dataset files are malformed or break a dataset rule."""


def _req(doc: Mapping[str, Any], key: str, kind: type) -> Any:
    value = doc.get(key)
    if not isinstance(value, kind) or isinstance(value, bool) and kind is not bool:
        raise DatasetError(f"`{key}` is missing or has the wrong type")
    return value


def parse_case(doc: Mapping[str, Any]) -> CaseSpec:
    executor = _req(doc, "executor", str)
    split = _req(doc, "split", str)
    if split not in SPLITS or executor not in (EXECUTOR_SHADOW, EXECUTOR_EXTERNAL):
        raise DatasetError("unknown split or executor")
    try:
        expected_class = OutcomeClass(_req(doc, "expected_outcome_class", str))
    except ValueError as exc:
        raise DatasetError("unknown expected_outcome_class") from exc
    snapshot = doc.get("snapshot")
    if executor == EXECUTOR_SHADOW and not isinstance(snapshot, dict):
        raise DatasetError("a shadow case needs a frozen input snapshot")
    expected = doc.get("expected")
    if expected is not None and not isinstance(expected, dict):
        raise DatasetError("`expected` must be an object")
    expected = expected or None  # an empty oracle is no oracle
    codes = doc.get("expected_reason_codes", [])
    if not isinstance(codes, list) or not all(isinstance(c, str) for c in codes):
        raise DatasetError("`expected_reason_codes` must be a list of strings")
    eligible = _req(doc, "eligible", bool)
    if not eligible and not doc.get("ineligible_reason"):
        raise DatasetError("a case that is not eligible declares why (EVAL section 3.2)")
    return CaseSpec(
        case_key=_req(doc, "case_id", str),
        category=_req(doc, "category", str),
        split=split,
        adversarial=_req(doc, "adversarial", bool),
        executor=executor,
        eligible=eligible,
        expected_class=expected_class,
        expected=expected,
        expected_reason_codes=tuple(codes),
        tolerance=str(doc.get("tolerance", "0")),
        snapshot=snapshot,
        external_note=doc.get("external_note") or doc.get("ineligible_reason"),
    )


def case_document(case: CaseSpec) -> dict[str, Any]:
    return {
        "case_key": case.case_key,
        "split": case.split,
        "adversarial": case.adversarial,
        "definition": case.definition(),
        "expected": None if case.expected is None else dict(case.expected),
    }


def dataset_content_hash(
    name: str,
    version_no: int,
    designation: str,
    provenance: Mapping[str, Any],
    data_handling: str,
    cases: Sequence[CaseSpec],
) -> bytes:
    doc = {
        "name": name,
        "version_no": version_no,
        "designation": designation,
        "provenance": dict(provenance),
        "data_handling": data_handling,
        "cases": [case_document(c) for c in sorted(cases, key=lambda c: c.case_key)],
    }
    return hashlib.sha256(b"relayforge.eval.dataset.v1\x00" + canonical_json(doc)).digest()


@dataclass(frozen=True)
class DatasetBundle:
    name: str
    version_no: int
    designation: str
    provenance: Mapping[str, Any]
    data_handling: str
    thresholds: Mapping[str, Any]
    cases: tuple[CaseSpec, ...]

    @property
    def content_hash(self) -> bytes:
        return dataset_content_hash(
            self.name, self.version_no, self.designation, self.provenance, self.data_handling, self.cases
        )

    @property
    def threshold_hash(self) -> bytes:
        return threshold_hash(self.thresholds)


def build_bundle(
    manifest: Mapping[str, Any], thresholds: Mapping[str, Any], case_docs: Sequence[Mapping[str, Any]]
) -> DatasetBundle:
    designation = _req(manifest, "designation", str)
    if designation not in DESIGNATIONS:
        raise DatasetError("designation is SYNTHETIC or PUBLIC (or reviewed sanitized feedback)")
    validate_threshold_schema(thresholds)  # the dataset's own file is the superseded schema, not the gate set
    cases = tuple(parse_case(d) for d in case_docs)
    keys = [c.case_key for c in cases]
    if len(set(keys)) != len(keys):
        raise DatasetError("duplicate case id")
    for split in SPLITS:  # EVAL-34: the catalogue is present in both splits
        have = {c.category for c in cases if c.split == split}
        absent = set(manifest.get("catalogue", [])) - have
        if absent:
            raise DatasetError(f"split {split} lacks categories {sorted(absent)}")
    provenance = _req(manifest, "provenance", dict)
    return DatasetBundle(
        name=_req(manifest, "dataset_id", str),
        version_no=_req(manifest, "dataset_version", int),
        designation=designation,
        provenance=provenance,
        data_handling=_req(manifest, "data_handling", str),
        thresholds=thresholds,
        cases=cases,
    )
