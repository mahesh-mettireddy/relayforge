"""Read a dataset directory (`evals/<dataset>/`) into a DatasetBundle. File access only, no database."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from relayforge.application.evaluation.dataset import DatasetBundle, DatasetError, build_bundle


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
