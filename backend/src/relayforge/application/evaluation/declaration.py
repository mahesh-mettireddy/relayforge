"""The declaration of a threshold file (EVAL-12, EVALUATION_SPEC section 8 step 1, OI-01, OI-08).

A threshold file is versioned and declared before any evaluation that uses it. The declaration records the
raw file digest, the canonical threshold hash frozen into `eval_runs.environment`, the declaration time and
the dataset and grader hashes of the complete configuration. A run is refused when the file in use does not
hash to the declared values. A changed threshold is a new version with a new declaration. Nothing here edits
a declaration.
"""

from __future__ import annotations

import hashlib
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from relayforge.application.evaluation.verdict import threshold_hash
from relayforge.domain.errors import DomainError

SCHEMA_VERSION = 1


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

    def to_json(self) -> dict[str, Any]:
        doc: dict[str, Any] = {
            "schema_version": SCHEMA_VERSION,
            "thresholds_file": self.thresholds_file,
            "file_sha256": self.file_sha256,
            "threshold_hash": self.threshold_hash,
            "declared_at": self.declared_at,
        }
        if self.dataset_hash is not None:
            doc["dataset_hash"] = self.dataset_hash
        if self.grader_hash is not None:
            doc["grader_hash"] = self.grader_hash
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
    )


def parse(doc: Mapping[str, Any]) -> ThresholdDeclaration:
    try:
        if doc["schema_version"] != SCHEMA_VERSION:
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
