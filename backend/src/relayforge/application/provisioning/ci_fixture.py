"""The exact SQL surface approved for the disposable CI connector."""

import json
from pathlib import Path
from typing import Any


def sql_manifest() -> dict[str, Any]:
    manifest: dict[str, Any] = json.loads(
        Path(__file__).with_name("ci_sql_manifest.json").read_text(encoding="utf-8")
    )
    return manifest
