"""List and destroy expired backup sets (RET-08, RET-09). Dry run by default.

Scans one directory for sets named rfbackup_<timestamp> and reads expires_utc from each manifest. Expired sets
are only listed unless --delete and --i-understand-destructive are both given. Sets whose manifest cannot be read
are reported as UNREADABLE and never deleted. Symlinks are never followed or removed. Nothing outside the scanned
directory is touched, and copies made off-host (docs/operations/BACKUP_OFFHOST_COPY.md) must be expired by the
operator on that storage: this tool cannot reach them.

Example (run from a scheduler, then alert on exit 4):
  python scripts/ops/expire_backups.py --backup-root /srv/rf-backups --delete --i-understand-destructive
"""
from __future__ import annotations

import argparse
import json
import re
import shutil
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Optional

sys.path.insert(0, str(Path(__file__).resolve().parent))
from ops_common import MANIFEST_NAME, OpsError, check_durable_location, emit  # noqa: E402

SET_NAME = re.compile(r"^rfbackup_\d{8}T\d{6}Z$")


def scan(root: Path, now: datetime) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {"expired": [], "valid": [], "unreadable": []}
    for d in sorted(root.iterdir()):
        if not SET_NAME.match(d.name) or d.is_symlink() or not d.is_dir():
            continue
        try:
            m = json.loads((d / MANIFEST_NAME).read_text(encoding="utf-8"))
            exp = datetime.fromisoformat(m["expires_utc"])
        except (OSError, ValueError, KeyError, TypeError):
            out["unreadable"].append(d.name)
            continue
        if exp.tzinfo is None:
            exp = exp.replace(tzinfo=timezone.utc)
        out["expired" if now >= exp else "valid"].append(d.name)
    return out


def run(root: str, delete: bool, acknowledged: bool, now: Callable[[], datetime] = lambda: datetime.now(timezone.utc)) -> dict:
    if delete and not acknowledged:
        raise OpsError("refusing to delete without --i-understand-destructive")
    base = check_durable_location(root, "backup root")
    if not base.is_dir():
        raise OpsError(f"backup root {base} does not exist")
    res = scan(base, now())
    res["deleted"] = []
    if delete:
        for name in res["expired"]:
            shutil.rmtree(base / name)
            res["deleted"].append(name)
    return res


def main(argv: Optional[list[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--backup-root", required=True)
    ap.add_argument("--delete", action="store_true")
    ap.add_argument("--i-understand-destructive", action="store_true")
    a = ap.parse_args(argv)
    try:
        res = run(a.backup_root, a.delete, a.i_understand_destructive)
    except OpsError as e:
        emit(f"REFUSED: {e}")
        return 2
    for key in ("valid", "expired", "unreadable", "deleted"):
        for name in res[key]:
            emit(f"{key.upper()}: {name}")
    if res["unreadable"]:
        emit("unreadable sets were not deleted. Inspect them by hand")
    if res["expired"] and not a.delete:
        emit("expired sets exist. Re-run with --delete --i-understand-destructive. Expire off-host copies separately")
    return 4 if (res["unreadable"] or (res["expired"] and not a.delete)) else 0


if __name__ == "__main__":
    sys.exit(main())
