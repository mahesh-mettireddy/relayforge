#!/usr/bin/env python3
"""Write the declaration of a threshold file (EVAL-12, B3-06).

The declaration records the raw file digest, the canonical threshold hash, the content hash of the dataset in
the same directory, the grader hash and the list of grader files it covers, and the declaration time. Declare
BEFORE any run that uses the file, and commit the declaration. The command refuses to overwrite a declaration.

Usage: declare_thresholds.py evals/financial-reconciliation/thresholds.v2.json
Run it with the backend virtualenv, so the grader hash is the one of the code that will run the evaluation.
"""

from __future__ import annotations

import json
import sys
from datetime import UTC, datetime
from pathlib import Path

from relayforge.application.evaluation.declaration import declare
from relayforge.application.evaluation.grading import grader_hash
from relayforge.application.evaluation.verdict import validate_thresholds
from relayforge.infrastructure.evaluation import load_dataset_dir


def main(argv: list[str]) -> int:
    if len(argv) != 1:
        print(__doc__, file=sys.stderr)
        return 2
    path = Path(argv[0]).resolve()
    out = path.with_suffix(".declaration.json")
    if out.exists():
        print(f"{out.name} exists: a declaration is never edited", file=sys.stderr)
        return 1
    raw = path.read_bytes()
    thresholds = json.loads(raw)
    validate_thresholds(thresholds)
    declaration = declare(
        thresholds_file=path.name,
        raw=raw,
        thresholds=thresholds,
        declared_at=datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        dataset_hash=load_dataset_dir(path.parent).content_hash,
        grader_hash=grader_hash(),
    )
    out.write_text(json.dumps(declaration.to_json(), indent=2, sort_keys=True) + "\n")
    print(f"declared {path.name} at {declaration.declared_at} in {out.name}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
