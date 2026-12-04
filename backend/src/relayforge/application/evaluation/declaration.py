"""The declaration of a threshold file (EVAL-12, EVALUATION_SPEC section 8 step 1, OI-01, OI-08).

A threshold file is versioned and declared before any evaluation that uses it. The declaration records the
raw file digest, the canonical threshold hash frozen into `eval_runs.environment`, the declaration time and
the dataset and grader hashes of the complete configuration. A run is refused when the file in use does not
hash to the declared values. A changed threshold is a new version with a new declaration. Nothing here edits
a declaration.

Schema 2 (B3-06) additionally names the grader files its grader hash covers (`GRADER_FILES`). Schema 1
declared a grader hash over `grading.py` only, so a verdict function could change after it. A schema 1
declaration is superseded and no run or activation accepts it (`require_current`).
"""

from __future__ import annotations

import hashlib
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from relayforge.application.evaluation.grading import GRADER_FILES, grader_hash
from relayforge.application.evaluation.verdict import threshold_hash
from relayforge.domain.errors import DomainError

SCHEMA_VERSION = 2
SUPERSEDED_SCHEMA_VERSIONS = (1,)


class ThresholdDeclarationError(DomainError):
    err_code = "THRESHOLD_DECLARATION"


@dataclass(frozen=True)
class ThresholdDeclaration:
    thresholds_file: str
    file_sha256: str
    threshold_hash: str
    declared_at: str
    dataset_hash: str | None = None
    grader_hash: str | None = None
    grader_files: tuple[str, ...] | None = None
    schema_version: int = SCHEMA_VERSION

    def to_json(self) -> dict[str, Any]:
        doc: dict[str, Any] = {
            "schema_version": self.schema_version,
            "thresholds_file": self.thresholds_file,
            "file_sha256": self.file_sha256,
            "threshold_hash": self.threshold_hash,
            "declared_at": self.declared_at,
        }
        if self.dataset_hash is not None:
            doc["dataset_hash"] = self.dataset_hash
        if self.grader_hash is not None:
            doc["grader_hash"] = self.grader_hash
        if self.grader_files is not None:
            doc["grader_files"] = list(self.grader_files)
        return doc


def declare(
    *,
    thresholds_file: str,
    raw: bytes,
    thresholds: Mapping[str, Any],
    declared_at: str,
    dataset_hash: bytes | None = None,
    grader_hash: bytes | None = None,
) -> ThresholdDeclaration:
    """Declare `raw`, the exact bytes of the file. `declared_at` is an RFC 3339 UTC instant."""
    datetime.fromisoformat(declared_at.replace("Z", "+00:00"))
    return ThresholdDeclaration(
        thresholds_file,
        hashlib.sha256(raw).hexdigest(),
        threshold_hash(thresholds).hex(),
        declared_at,
        dataset_hash.hex() if dataset_hash is not None else None,
        grader_hash.hex() if grader_hash is not None else None,
        tuple(sorted(GRADER_FILES)) if grader_hash is not None else None,
    )


def parse(doc: Mapping[str, Any]) -> ThresholdDeclaration:
    try:
        version = doc["schema_version"]
        if version not in (SCHEMA_VERSION, *SUPERSEDED_SCHEMA_VERSIONS):
            raise ThresholdDeclarationError("unsupported declaration schema version")
        for key in ("file_sha256", "threshold_hash"):
            if len(bytes.fromhex(doc[key])) != 32:
                raise ThresholdDeclarationError(f"{key} is not a SHA-256 digest")
        datetime.fromisoformat(str(doc["declared_at"]).replace("Z", "+00:00"))
        return ThresholdDeclaration(
            str(doc["thresholds_file"]),
            doc["file_sha256"],
            doc["threshold_hash"],
            str(doc["declared_at"]),
            doc.get("dataset_hash"),
            doc.get("grader_hash"),
            tuple(doc["grader_files"]) if doc.get("grader_files") is not None else None,
            version,
        )
    except (KeyError, TypeError, ValueError) as exc:
        raise ThresholdDeclarationError("the threshold declaration is malformed") from exc


def verify(
    declaration: ThresholdDeclaration, *, raw: bytes, thresholds: Mapping[str, Any]
) -> ThresholdDeclaration:
    """Refuse a threshold file that is not the declared one, byte for byte and as a canonical document."""
    if hashlib.sha256(raw).hexdigest() != declaration.file_sha256:
        raise ThresholdDeclarationError("the thresholds file differs from the declared file hash (EVAL-12)")
    if threshold_hash(thresholds).hex() != declaration.threshold_hash:
        raise ThresholdDeclarationError("the thresholds differ from the declared threshold hash (EVAL-12)")
    return declaration


def declared_instant(declared_at: str) -> datetime:
    """The declaration time as an aware UTC instant (a time without an offset is read as UTC)."""
    instant = datetime.fromisoformat(declared_at.replace("Z", "+00:00"))
    return instant if instant.tzinfo else instant.replace(tzinfo=UTC)


CLOCK_SKEW = timedelta(minutes=5)


def dataset_created_at(provenance: Mapping[str, Any], registered_at: datetime | None = None) -> datetime:
    """The time from which thresholds can be declared for a dataset (B3-02).

    The creation time the dataset records in its provenance (`created`, a date or an RFC 3339 instant) when
    it has one: the provenance is part of the content hash that the declaration pins, so a committed dataset
    keeps its authored time in every environment it is registered in. Otherwise its registration time.
    Raises ThresholdDeclarationError when neither is known or `created` cannot be read."""
    raw = provenance.get("created") if isinstance(provenance, Mapping) else None
    if raw:
        try:
            return declared_instant(str(raw))
        except ValueError as exc:
            raise ThresholdDeclarationError("the dataset provenance has an unreadable creation time") from exc
    if registered_at is None:
        raise ThresholdDeclarationError("the dataset records no creation or registration time")
    return registered_at if registered_at.tzinfo else registered_at.replace(tzinfo=UTC)


def require_current(
    declaration: ThresholdDeclaration,
    *,
    thresholds: Mapping[str, Any],
    dataset_hash: bytes | None = None,
    now: datetime | None = None,
    dataset_created: datetime | None = None,
) -> ThresholdDeclaration:
    """Refuse a declaration that is not the current, complete one (B3-01, B3-06, EVAL-12).

    Current means: schema 2, the grader files and grader hash of this build, a dataset hash, the hash of
    `thresholds`, and a declaration time that is not in the future."""
    if declaration.schema_version != SCHEMA_VERSION:
        raise ThresholdDeclarationError(
            f"declaration schema {declaration.schema_version} is superseded: its grader hash does not cover "
            "the verdict code"
        )
    if declaration.threshold_hash != threshold_hash(thresholds).hex():
        raise ThresholdDeclarationError("the thresholds differ from the declared threshold hash (EVAL-12)")
    current_files = tuple(sorted(GRADER_FILES))
    if declaration.grader_hash != grader_hash().hex() or declaration.grader_files != current_files:
        raise ThresholdDeclarationError("the grader differs from the declared grader files and hash")
    if declaration.dataset_hash is None:
        raise ThresholdDeclarationError("the declaration names no dataset hash")
    if dataset_hash is not None and declaration.dataset_hash != dataset_hash.hex():
        raise ThresholdDeclarationError("the dataset differs from the declared dataset hash")
    declared = declared_instant(declaration.declared_at)
    if declared > (now or datetime.now(UTC)) + CLOCK_SKEW:
        raise ThresholdDeclarationError("the thresholds are declared in the future")
    # Declarations carry whole seconds (scripts/eval/declare_thresholds.py), so compare at that resolution.
    if dataset_created is not None and declared < dataset_created.replace(microsecond=0):
        raise ThresholdDeclarationError(
            "the thresholds are declared before the dataset was created (backdated)"
        )
    return declaration
