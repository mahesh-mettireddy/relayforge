"""Logical backup of the RelayForge databases (TASK-47, DEP-RB-03 backup procedure, DEP-21).

Per database: role checks, pg_dump -Fc, sha256, encryption, sha256 of the ciphertext. One manifest per
backup set. Refuses the owner and service roles, repository and ephemeral output paths, and any
existing backup directory. Prints no secrets: credentials come from a libpq password file path only.

Example:
  python scripts/ops/backup.py --out-dir /srv/rf-backups --key-file /etc/rf/backup.key \
    --database app=relayforge --database temporal=temporal --database temporal_visibility=temporal_visibility \
    --host db --port 5432 --user rf_backup --pgpassfile /run/secrets/pgpass \
    --retention-days <N from RET-08> --app-version <release> --temporal-version <version> --quiesce-attested
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable, Optional

sys.path.insert(0, str(Path(__file__).resolve().parent))
from ops_common import (  # noqa: E402
    DENIED_BACKUP_ROLES, KINDS, MANIFEST_DIGEST_NAME, MANIFEST_FORMAT, MANIFEST_NAME, Conn, Encryptor,
    MANIFEST_MAC_NAME, OpenSSLEncryptor, OpsError, Runner, SubprocessRunner, check_durable_location, check_key_file,
    check_pgpassfile, check_role, check_sslmode, collect_tenant_counts, collect_watermarks, emit, ident, manifest_mac,
    private_staging_dir, psql, safe_stderr, sha256_file,
)

ROLE_CHECK_SQL = (
    "SELECT r.rolsuper, r.rolbypassrls, current_user, "
    "(SELECT count(*) FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
    " WHERE c.relowner = r.oid AND n.nspname NOT IN ('pg_catalog', 'information_schema', 'pg_toast'))::text "
    "FROM pg_roles r WHERE r.rolname = current_user"
)


def parse_databases(specs: list[str]) -> dict[str, str]:
    if not specs:
        raise OpsError("select databases explicitly with --database kind=name (kinds: " + ", ".join(KINDS) + ")")
    out: dict[str, str] = {}
    for spec in specs:
        kind, sep, name = spec.partition("=")
        if not sep or kind not in KINDS:
            raise OpsError(f"--database {spec!r}: expected kind=name with kind one of {', '.join(KINDS)}")
        if kind in out:
            raise OpsError(f"database kind {kind} given twice")
        out[kind] = ident(name, "database name")
    return out


def verify_backup_role(runner: Runner, conn: Conn, kind: str, dbname: str) -> None:
    rows = psql(runner, conn, dbname, ROLE_CHECK_SQL)
    if not rows:
        raise OpsError(f"cannot read role attributes for {conn.user} in {dbname}")
    sup, bypass, current, owned = rows[0]
    if current != conn.user:
        raise OpsError(f"connected as {current}, expected {conn.user}")
    if sup == "t":
        raise OpsError(f"role {current} is a superuser. Use a dedicated read-only backup role")
    if int(owned) > 0:
        raise OpsError(f"role {current} owns {owned} objects in {dbname}. The owner role must not take backups")
    if kind == "app" and bypass != "t":
        raise OpsError(f"role {current} lacks BYPASSRLS. A dump would fail or miss rows (DATA-ROL-01)")


def pg_version(runner: Runner, program: str) -> str:
    r = runner.run([program, "--version"])
    return r.stdout.strip() if r.returncode == 0 else "unknown"


def run_backup(
    *, out_dir: str, key_file: Optional[str], databases: list[str], host: str, port: str, user: str,
    temporal_user: Optional[str], pgpassfile: Optional[str], retention_days: int, app_version: str,
    temporal_version: str, quiesce_attested: bool, runner: Runner, encryptor: Optional[Encryptor] = None,
    partial: bool = False, sslmode: Optional[str] = None,
    now: Callable[[], datetime] = lambda: datetime.now(timezone.utc),
) -> Path:
    dbs = parse_databases(databases)
    missing = [k for k in KINDS if k not in dbs]
    if missing and not partial:
        raise OpsError("DEP-21 needs the application and both Temporal databases. Missing: " + ", ".join(missing)
                       + ". Pass --partial to take an incomplete set, which the manifest records")
    check_sslmode(sslmode)
    pgpassfile = check_pgpassfile(pgpassfile)
    check_role(user, DENIED_BACKUP_ROLES, "backups")
    t_user = check_role(temporal_user or user, DENIED_BACKUP_ROLES, "backups")
    if retention_days < 1:
        raise OpsError("--retention-days must be at least 1 and must come from the retention policy (RET-08)")
    if not app_version or not temporal_version:
        raise OpsError("--app-version and --temporal-version are required for the manifest")
    base = check_durable_location(out_dir, "output directory")
    if not base.is_dir():
        raise OpsError(f"output directory {base} does not exist")
    if encryptor is None:
        if not key_file:
            raise OpsError("--key-file is required. Unencrypted backups are not supported")
        encryptor = OpenSSLEncryptor(runner, check_key_file(key_file, base))

    started = now()
    set_dir = base / f"rfbackup_{started.strftime('%Y%m%dT%H%M%SZ')}"
    try:
        set_dir.mkdir(mode=0o700)
    except FileExistsError:
        raise OpsError(f"{set_dir} already exists. Backups are never overwritten") from None
    try:
        manifest = _dump_all(runner, encryptor, set_dir, base, dbs, host, port, user, t_user, pgpassfile, sslmode)
    except BaseException:
        shutil.rmtree(set_dir, ignore_errors=True)
        raise
    finished = now()
    manifest.update({
        "format_version": MANIFEST_FORMAT,
        "created_utc": started.isoformat(),
        "window_start_utc": started.isoformat(),
        "window_end_utc": finished.isoformat(),
        "retention_days": retention_days,
        "expires_utc": (finished + timedelta(days=retention_days)).isoformat(),
        "app_version": app_version,
        "temporal_version": temporal_version,
        "quiesce_attested": bool(quiesce_attested),
        "partial": bool(missing),
        "missing_kinds": missing,
        "tool": {"pg_dump": pg_version(runner, "pg_dump")},
        "note": "Erased data remains in this backup until expires_utc (RET-08, DATA-ART-05).",
    })
    mp = set_dir / MANIFEST_NAME
    mp.write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    os.chmod(mp, 0o600)
    side = set_dir / MANIFEST_DIGEST_NAME
    side.write_text(f"{sha256_file(mp)}  {MANIFEST_NAME}\n", encoding="utf-8")
    os.chmod(side, 0o600)
    key = getattr(encryptor, "key_file", None)
    if key is not None:  # the test-only cipher has no key and therefore no authenticated manifest
        mac = set_dir / MANIFEST_MAC_NAME
        mac.write_text(f"{manifest_mac(key, mp.read_bytes())}  {MANIFEST_NAME}\n", encoding="utf-8")
        os.chmod(mac, 0o600)
    return set_dir


def _dump_all(runner, encryptor, set_dir, base, dbs, host, port, user, t_user, pgpassfile, sslmode) -> dict:
    manifest: dict = {"databases": [], "alembic_version": None, "tenant_row_counts": {}, "watermarks": {}}
    # Plaintext dumps live in a private 0700 directory outside the backup target, removed in `finally`.
    staging_dir = private_staging_dir(base, "backup")
    try:
        for kind in KINDS:
            if kind not in dbs:
                continue
            name = dbs[kind]
            conn = Conn(host, port, user if kind == "app" else t_user, pgpassfile, sslmode)
            verify_backup_role(runner, conn, kind, name)
            if kind == "app":
                rows = psql(runner, conn, name, "SELECT version_num FROM alembic_version")
                if len(rows) != 1:
                    raise OpsError("alembic_version must hold exactly one row")
                manifest["alembic_version"] = rows[0][0]
            server = psql(runner, conn, name, "SHOW server_version")[0][0]
            staging = staging_dir / f"{kind}.dump"
            final = set_dir / f"{kind}.dump.enc"
            argv = ["pg_dump", "--format=custom", *conn.args(), "--dbname", name, "--file", str(staging)]
            r = runner.run(argv, conn.env())
            if r.returncode != 0:
                raise OpsError(f"pg_dump failed for {kind}: {safe_stderr(r.stderr)}")
            if not staging.is_file():
                raise OpsError(f"pg_dump reported success but wrote no file for {kind}")
            os.chmod(staging, 0o600)
            plain_sha = sha256_file(staging)
            encryptor.encrypt(staging, final)
            staging.unlink()
            if kind == "app":  # read after the dump so a write between the two cannot make restore report a false STOP
                manifest["tenant_row_counts"] = collect_tenant_counts(runner, conn, name)
                manifest["watermarks"] = collect_watermarks(runner, conn, name)
            os.chmod(final, 0o600)
            manifest["databases"].append({
                "kind": kind, "name": name, "server_version": server, "file": final.name, "cipher": encryptor.cipher,
                "sha256_plaintext": plain_sha, "sha256_ciphertext": sha256_file(final), "size_bytes": final.stat().st_size,
            })
    finally:
        shutil.rmtree(staging_dir, ignore_errors=True)
    return manifest


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--out-dir", required=True, help="existing durable directory outside the repository")
    p.add_argument("--key-file", required=True, help="file holding the encryption secret (mode 0600)")
    p.add_argument("--database", action="append", default=[], help="kind=name, repeat per database")
    p.add_argument("--host", required=True)
    p.add_argument("--port", default="5432")
    p.add_argument("--user", required=True, help="backup role (rf_backup for the application database)")
    p.add_argument("--temporal-user", help="read-only role for the Temporal databases, default --user")
    p.add_argument("--pgpassfile", help="libpq password file path, never a password")
    p.add_argument("--retention-days", type=int, required=True, help="from the retention policy (RET-08)")
    p.add_argument("--app-version", required=True)
    p.add_argument("--temporal-version", required=True)
    p.add_argument("--partial", action="store_true",
                   help="allow a set without all of app, temporal and temporal_visibility. The manifest records it")
    p.add_argument("--sslmode", help="libpq sslmode. Default verify-full for network hosts, none for unix sockets")
    p.add_argument("--quiesce-attested", action="store_true",
                   help="operator confirms admission stopped, relay stopped and workers drained (DEP-RB-03 step 2)")
    return p


def main(argv: Optional[list[str]] = None) -> int:
    a = build_parser().parse_args(argv)
    try:
        d = run_backup(
            out_dir=a.out_dir, key_file=a.key_file, databases=a.database, host=a.host, port=a.port, user=a.user,
            temporal_user=a.temporal_user, pgpassfile=a.pgpassfile, retention_days=a.retention_days,
            app_version=a.app_version, temporal_version=a.temporal_version, quiesce_attested=a.quiesce_attested,
            partial=a.partial, sslmode=a.sslmode, runner=SubprocessRunner(),
        )
    except OpsError as e:
        emit(f"REFUSED: {e}")
        return 2
    emit(f"backup written to {d}")
    emit("next: copy off-host (docs/operations/BACKUP_OFFHOST_COPY.md) and record the location and manifest digest")
    if not a.quiesce_attested:
        emit("warning: quiesce was not attested, the application and Temporal dumps may not match each other")
    return 0


if __name__ == "__main__":
    sys.exit(main())
