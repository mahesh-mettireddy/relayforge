"""Gate that must pass before admission, writes and model dispatch are re-enabled after a restore.

It changes nothing. It validates an authorization file written by a human after the reconciliation report
exists (DEP-RB-03 restore step 4g and 6). Exit 0 means the authorization is complete and consistent.

Authorization file (JSON):
  {"scope": "reopen-admission-and-enable-write-and-model-dispatch",
   "backup_id": "<sha256 of manifest.json>", "target_db": "<restored database>",
   "reconciliation_report": "<path>", "reconciliation_report_sha256": "<sha256 of that file>",
   "unresolved_items_acknowledged": true, "authorized_by": "<name or id>", "authorized_at": "<ISO 8601 UTC>"}
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Optional

sys.path.insert(0, str(Path(__file__).resolve().parent))
from ops_common import OpsError, emit, load_manifest, sha256_file  # noqa: E402

SCOPE = "reopen-admission-and-enable-write-and-model-dispatch"
REQUIRED = ("scope", "backup_id", "target_db", "reconciliation_report", "reconciliation_report_sha256",
            "unresolved_items_acknowledged", "authorized_by", "authorized_at")


def check_authorization(
    auth_path: str, backup_dir: str, target_db: str,
    now: Callable[[], datetime] = lambda: datetime.now(timezone.utc),
) -> None:
    p = Path(auth_path)
    if not p.is_file():
        raise OpsError("no authorization file. Admission, writes and model dispatch stay disabled")
    try:
        auth = json.loads(p.read_text(encoding="utf-8"))
    except json.JSONDecodeError as e:
        raise OpsError(f"authorization file is not valid JSON: {e}") from None
    missing = [k for k in REQUIRED if k not in auth or auth[k] in ("", None)]
    if missing:
        raise OpsError("authorization file is missing: " + ", ".join(missing))
    if auth["scope"] != SCOPE:
        raise OpsError(f"scope must be exactly {SCOPE!r}")
    if auth["unresolved_items_acknowledged"] is not True:
        raise OpsError("unresolved_items_acknowledged must be true")
    manifest, digest = load_manifest(Path(backup_dir))
    if auth["backup_id"] != digest:
        raise OpsError("backup_id does not match the manifest digest of --backup-dir")
    if auth["target_db"] != target_db:
        raise OpsError("target_db does not match --target-db")
    report = Path(auth["reconciliation_report"])
    if not report.is_file():
        raise OpsError("reconciliation report not found. Do not continue before it exists")
    if sha256_file(report) != auth["reconciliation_report_sha256"]:
        raise OpsError("reconciliation report changed after it was authorized")
    try:
        at = datetime.fromisoformat(auth["authorized_at"])
    except ValueError:
        raise OpsError("authorized_at is not an ISO 8601 timestamp") from None
    if at.tzinfo is None:
        raise OpsError("authorized_at needs a UTC offset")
    if at > now():
        raise OpsError("authorized_at is in the future")
    if at < datetime.fromisoformat(manifest["created_utc"]):
        raise OpsError("authorized_at is before the backup was taken")


def main(argv: Optional[list[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--authorization", required=True)
    ap.add_argument("--backup-dir", required=True)
    ap.add_argument("--target-db", required=True)
    a = ap.parse_args(argv)
    try:
        check_authorization(a.authorization, a.backup_dir, a.target_db)
    except OpsError as e:
        emit(f"NOT AUTHORIZED: {e}")
        return 2
    emit("authorization file is complete and consistent. This tool changed nothing. Follow restore step 5 order.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
