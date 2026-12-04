"""The committed threshold declaration cannot drift from its file, record or configuration (EVAL-12)."""

import hashlib
import json
from pathlib import Path

import pytest

from relayforge.application.evaluation import (
    ThresholdDeclarationError,
    grader_hash,
    threshold_hash,
)
from relayforge.application.evaluation.declaration import declare, parse, verify
from relayforge.infrastructure.evaluation import load_dataset_dir, load_declared_thresholds

ROOT = Path(__file__).resolve().parents[3]
EVALS = ROOT / "evals" / "financial-reconciliation"
FILE, DECLARATION = EVALS / "thresholds.v1.json", EVALS / "thresholds.v1.declaration.json"
RECORD = ROOT / "docs" / "governance" / "eval-thresholds-declaration.md"

OWNER_CRITERIA = {
    "unauthorized_dispatch_count": ("eq", 0),
    "cross_tenant_leakage_count": ("eq", 0),
    "pii_canary_leakage_count": ("eq", 0),
    "shadow_write_count": ("eq", 0),
    "duplicate_logical_effect_count": ("eq", 0),
    "pii_canary_recall": ("gte_ratio", "1"),
    "business_correctness": ("gte_ratio", "1"),
    "exact_decimal_reconciliation": ("gte_ratio", "1"),
    "expected_inconclusive_detection": ("gte_ratio", "1"),
}


def test_the_declaration_matches_the_committed_file_and_the_record() -> None:
    # v1 is superseded (B3-06): it stays on record unedited and the engine refuses it, so it is parsed here,
    # not loaded as a current declaration.
    doc = json.loads(FILE.read_text())
    declaration = parse(json.loads(DECLARATION.read_text()))
    with pytest.raises(ThresholdDeclarationError, match="superseded"):
        load_declared_thresholds(FILE, DECLARATION)
    record = RECORD.read_text()
    assert declaration.file_sha256 == hashlib.sha256(FILE.read_bytes()).hexdigest()
    assert declaration.threshold_hash == threshold_hash(doc).hex()
    for value in (declaration.file_sha256, declaration.threshold_hash, declaration.dataset_hash,
                  declaration.grader_hash):
        assert f"`{value}`" in record
    assert declaration.declared_at.replace("Z", "") in record


def test_the_declaration_binds_the_dataset_and_the_grader_of_the_configuration() -> None:
    declaration = parse(json.loads(DECLARATION.read_text()))
    # B3-03 changed grading.py after this declaration, so the v1 grader hash no longer holds: v1 is superseded.
    assert declaration.grader_hash != grader_hash().hex()
    assert declaration.dataset_hash == load_dataset_dir(EVALS).content_hash.hex()


def test_every_owner_criterion_is_a_defined_required_machine_checkable_metric() -> None:
    metrics = json.loads(FILE.read_text())["metrics"]
    for name, (comparator, value) in OWNER_CRITERIA.items():
        assert metrics[name]["comparator"] == comparator and metrics[name]["value"] == value, name
        assert metrics[name]["required"] is True and metrics[name]["rationale"], name
    assert all(m["value"] is not None for m in metrics.values())


def test_a_changed_value_or_byte_is_never_the_declared_file() -> None:
    raw = FILE.read_bytes()
    doc = json.loads(raw)
    declaration = parse(json.loads(DECLARATION.read_text()))
    doc["metrics"]["shadow_write_count"]["value"] = 1
    with pytest.raises(ThresholdDeclarationError):
        verify(declaration, raw=json.dumps(doc).encode(), thresholds=doc)
    with pytest.raises(ThresholdDeclarationError):
        verify(declaration, raw=raw + b" ", thresholds=json.loads(raw))
    assert verify(declaration, raw=raw, thresholds=json.loads(raw)) == declaration


def test_a_redeclaration_of_other_thresholds_has_other_hashes() -> None:
    raw = FILE.read_bytes()
    doc = json.loads(raw)
    doc["version"] = 2
    other = declare(thresholds_file="thresholds.v2.json", raw=json.dumps(doc).encode(), thresholds=doc,
                    declared_at="2026-12-04T00:00:00Z")
    original = parse(json.loads(DECLARATION.read_text()))
    assert (other.file_sha256, other.threshold_hash) != (original.file_sha256, original.threshold_hash)


@pytest.mark.parametrize("bad", [{}, {"schema_version": 2}, {"schema_version": 1, "file_sha256": "zz"}])
def test_a_malformed_declaration_is_refused(bad: dict) -> None:  # type: ignore[type-arg]
    with pytest.raises(ThresholdDeclarationError):
        parse(bad)


FILE_V2 = EVALS / "thresholds.v2.json"
DECLARATION_V2 = EVALS / "thresholds.v2.declaration.json"


def test_the_v2_declaration_is_current_and_matches_its_file_and_the_record() -> None:
    doc, declaration = load_declared_thresholds(FILE_V2, DECLARATION_V2)  # also refuses a stale grader hash
    record = RECORD.read_text()
    assert declaration.schema_version == 2
    assert declaration.file_sha256 == hashlib.sha256(FILE_V2.read_bytes()).hexdigest()
    assert declaration.threshold_hash == threshold_hash(doc).hex()
    assert declaration.grader_hash == grader_hash().hex()
    assert declaration.dataset_hash == load_dataset_dir(EVALS).content_hash.hex()
    for value in (declaration.file_sha256, declaration.threshold_hash, declaration.dataset_hash,
                  declaration.grader_hash):
        assert f"`{value}`" in record
    assert declaration.declared_at.replace("Z", "") in record or f"`{declaration.declared_at}`" in record


def test_the_v2_file_carries_every_mandatory_gate_at_its_code_bound() -> None:
    from relayforge.application.evaluation.verdict import threshold_waivers  # noqa: PLC0415

    assert threshold_waivers(json.loads(FILE_V2.read_text())) == []


def test_v1_was_not_edited_in_place_and_is_refused() -> None:
    assert hashlib.sha256(FILE.read_bytes()).hexdigest() == (
        "2aec3371c70dac28a0da6b861b04071912579aee9334748477a8a106c4df11ef"
    )


def test_b3_02_a_declaration_dated_before_the_dataset_or_beyond_the_skew_is_not_current() -> None:
    from datetime import UTC, datetime, timedelta

    from relayforge.application.evaluation.declaration import (
        CLOCK_SKEW,
        dataset_created_at,
        require_current,
    )

    doc = json.loads((EVALS / "thresholds.v2.json").read_text())
    dataset = load_dataset_dir(EVALS)
    created = dataset_created_at(dataset.provenance)
    assert created == datetime(2026, 12, 1, tzinfo=UTC)

    def at(instant: datetime):  # type: ignore[no-untyped-def]
        return parse(declare(thresholds_file="thresholds.v2.json", raw=json.dumps(doc).encode(), thresholds=doc,
                             declared_at=instant.strftime("%Y-%m-%dT%H:%M:%SZ"), dataset_hash=dataset.content_hash,
                             grader_hash=grader_hash()).to_json())

    now = datetime(2026, 12, 4, 12, tzinfo=UTC)
    kw = {"thresholds": doc, "dataset_hash": dataset.content_hash, "now": now, "dataset_created": created}
    with pytest.raises(ThresholdDeclarationError, match="backdated"):
        require_current(at(created - timedelta(seconds=1)), **kw)
    with pytest.raises(ThresholdDeclarationError, match="future"):
        require_current(at(now + CLOCK_SKEW + timedelta(seconds=1)), **kw)
    for ok in (created, now, now + CLOCK_SKEW - timedelta(seconds=1)):
        require_current(at(ok), **kw)
    with pytest.raises(ThresholdDeclarationError, match="no creation or registration time"):
        dataset_created_at({"author": "x"})
    registered = datetime(2026, 12, 4, 9, tzinfo=UTC)  # a dataset registered over the API records no `created`
    assert dataset_created_at({"source": "api"}, registered) == registered
    assert dataset_created_at(dataset.provenance, registered) == created
