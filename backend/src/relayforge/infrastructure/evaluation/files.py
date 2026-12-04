"""Read a dataset directory (`evals/<dataset>/`) into a DatasetBundle. File access only, no database."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from relayforge.application.evaluation.dataset import DatasetBundle, DatasetError, build_bundle
from relayforge.application.evaluation.declaration import (
    ThresholdDeclaration,
    ThresholdDeclarationError,
    parse,
    require_current,
    verify,
)
from relayforge.application.evaluation.verdict import ThresholdError, validate_thresholds


def _json(path: Path) -> dict[str, Any]:
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise DatasetError(f"{path.name}: unreadable dataset file") from exc
    if not isinstance(doc, dict):
        raise DatasetError(f"{path.name}: not a JSON object")
    return doc


def load_dataset_dir(root: Path) -> DatasetBundle:
    manifest = _json(root / "manifest.json")
    thresholds = _json(root / "thresholds.json")
    docs: list[dict[str, Any]] = []
    for split_dir, split in (("dev", "TRAIN_DEV"), ("holdout", "HOLDOUT")):
        for path in sorted((root / split_dir).glob("*.json")):
            doc = _json(path)
            if doc.get("split") != split:  # a case file in the wrong directory would leak across the split
                raise DatasetError(
                    f"{path.name}: split `{doc.get('split')}` does not match directory {split_dir}"
                )
            docs.append(doc)
    return build_bundle(manifest, thresholds, docs)


def load_declared_thresholds(
    thresholds_path: Path, declaration_path: Path
) -> tuple[dict[str, Any], ThresholdDeclaration]:
    """Read a threshold file and refuse it unless it is exactly the declared one (EVAL-12).

    The declaration must be the current one (schema 2, the grader files of this build) and the file must waive
    no mandatory gate. A file without a declaration is never loaded."""
    try:
        raw = thresholds_path.read_bytes()
        doc = json.loads(raw)
        declaration = parse(json.loads(declaration_path.read_text(encoding="utf-8")))
    except (OSError, ValueError) as exc:
        raise ThresholdDeclarationError("the thresholds or their declaration are unreadable") from exc
    if not isinstance(doc, dict):
        raise ThresholdDeclarationError("the thresholds file is not a JSON object")
    try:
        validate_thresholds(doc)
    except ThresholdError as exc:
        raise ThresholdDeclarationError(str(exc)) from exc
    verified = verify(declaration, raw=raw, thresholds=doc)
    return doc, require_current(verified, thresholds=doc)
