"""Restore one RelayForge backup into a NEW, isolated database (TASK-47, DEP-RB-03 restore procedure).

One database kind per invocation (app, temporal or temporal_visibility), so the application and Temporal
restores are separate steps. The tool never restores over an existing non-empty database, never touches the
source database name, and never reopens admission. It prints the reconcile-only instructions, and
scripts/ops/reopen_gate.py must pass before anything writes or dispatches model calls again.

Example:
  python scripts/ops/restore.py --backup-dir /srv/rf-backups/rfbackup_20250101T000000Z --kind app \
    --target-db relayforge_restore_1 --host db --port 5432 --user rf_restore --pgpassfile /run/secrets/pgpass \
    --key-file /etc/rf/backup.key --i-understand-destructive
"""
from __future__ import annotations

import argparse
import shutil
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Optional

sys.path.insert(0, str(Path(__file__).resolve().parent))
from ops_common import (  # noqa: E402
    CIPHER_OPENSSL, CIPHER_TEST_ONLY, DENIED_RESTORE_ROLES, KINDS, MANIFEST_FORMAT, PROTECTED_DB_NAMES, REPO_ROOT,
    Conn, Encryptor, OpenSSLEncryptor, OpsError, Runner, SubprocessRunner, TestOnlyEncryptor, alembic_chain,
    check_key_file, check_pgpassfile, check_role, check_sslmode, collect_tenant_counts, emit, ident, load_manifest,
    private_staging_dir, psql, quote_ident, safe_stderr, sha256_file, verify_manifest_mac,
)
from reconcile_sql import CHECKS, RLS_CHECK_SQL  # noqa: E402

DEFAULT_MIGRATIONS = REPO_ROOT / "backend" / "migrations" / "versions"
NON_EMPTY_SQL = (
    "SELECT (SELECT count(*) FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
    " WHERE n.nspname NOT IN ('pg_catalog','information_schema','pg_toast'))::text, "
    "(SELECT count(*) FROM pg_namespace WHERE nspname NOT IN ('pg_catalog','information_schema','pg_toast','public') "
    " AND nspname NOT LIKE 'pg_temp_%' AND nspname NOT LIKE 'pg_toast_temp_%')::text"
)
# Objects that are not relations: a database holding only these is still not empty (T25 safeguard 9).
NON_RELATION_SQL = (
    "SELECT (SELECT count(*) FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace "
    " WHERE n.nspname NOT IN ('pg_catalog','information_schema'))::text, "
    "(SELECT count(*) FROM pg_type t JOIN pg_namespace n ON n.oid = t.typnamespace "
    " WHERE n.nspname NOT IN ('pg_catalog','information_schema','pg_toast') "
    " AND t.typtype IN ('e','d','r','m'))::text, "
    "(SELECT count(*) FROM pg_largeobject_metadata)::text, "
    "(SELECT count(*) FROM pg_extension WHERE extname <> 'plpgsql')::text"
)
# The dump names rf_admin as owner, so the restoring role must be able to SET ROLE rf_admin (DATA-ROL-01).
OWNER_ROLE = "rf_admin"
ROLE_PREFLIGHT_SQL = (
    "SELECT (SELECT count(*) FROM pg_roles WHERE rolname = '" + OWNER_ROLE + "')::text, "
    "CASE WHEN EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '" + OWNER_ROLE + "') "
    "THEN pg_has_role(current_user, '" + OWNER_ROLE + "', 'USAGE')::text ELSE 'f' END, "
    "(SELECT rolcreatedb OR rolsuper FROM pg_roles WHERE rolname = current_user)::text"
)


def validate_manifest(m: dict, kind: str, now: datetime) -> dict:
    if m.get("format_version") != MANIFEST_FORMAT:
        raise OpsError(f"unsupported manifest format {m.get('format_version')!r}")
    for key in ("created_utc", "expires_utc", "app_version", "temporal_version", "databases"):
        if key not in m:
            raise OpsError(f"manifest is missing {key}")
    expires = datetime.fromisoformat(m["expires_utc"])
    if expires.tzinfo is None:
        expires = expires.replace(tzinfo=timezone.utc)
    if now >= expires:
        raise OpsError(f"backup expired at {m['expires_utc']}. Expired backups must be destroyed, not restored (RET-08)")
    entry = next((d for d in m["databases"] if d.get("kind") == kind), None)
    if entry is None:
        raise OpsError(f"manifest holds no {kind} database")
    return entry


def check_alembic(manifest: dict, migrations_dir: Path) -> Optional[str]:
    rev = manifest.get("alembic_version")
    if not rev:
        raise OpsError("manifest has no alembic_version for the application database")
    chain = alembic_chain(migrations_dir)
    if rev not in chain:
        raise OpsError(f"backup schema revision {rev} is not in this release's migration chain {chain}")
    if rev != chain[-1]:
        return f"backup schema {rev} is older than head {chain[-1]}. Run the migrate job on the restored database"
    return None


def major(version: str) -> int:
    return int(version.split()[0].split(".")[0])


def run_restore(
    *, backup_dir: str, kind: str, target_db: str, host: str, port: str, user: str, pgpassfile: Optional[str],
    key_file: Optional[str], destructive_ack: bool, runner: Runner, expected_temporal_version: Optional[str] = None,
    expected_manifest_sha256: Optional[str] = None, migrations_dir: Path = DEFAULT_MIGRATIONS,
    allow_test_cipher: bool = False, allow_unpinned_manifest: bool = False, sslmode: Optional[str] = None,
    now: Callable[[], datetime] = lambda: datetime.now(timezone.utc),
) -> dict:
    if not destructive_ack:
        raise OpsError("refusing without --i-understand-destructive")
    if kind not in KINDS:
        raise OpsError(f"--kind must be one of {', '.join(KINDS)}")
    check_role(user, DENIED_RESTORE_ROLES, "restores")
    ident(target_db, "target database")
    if target_db in PROTECTED_DB_NAMES:
        raise OpsError(f"{target_db} is a protected database name")
    bdir = Path(backup_dir).resolve()
    check_sslmode(sslmode)
    pgpassfile = check_pgpassfile(pgpassfile)
    manifest, digest = load_manifest(bdir)
    if expected_manifest_sha256:
        if expected_manifest_sha256.lower() != digest:
            raise OpsError("manifest digest differs from --expected-manifest-sha256")
    elif not allow_unpinned_manifest:
        raise OpsError("--expected-manifest-sha256 (the digest recorded off-host at backup time) is required. "
                       "Use --allow-unpinned-manifest only for a drill on a set you just created")
    entry = validate_manifest(manifest, kind, now())
    if target_db == entry["name"]:
        raise OpsError(f"target {target_db} is the source database name. Restore goes to a new, isolated database")
    data = bdir / entry["file"]
    if not data.is_file():
        raise OpsError(f"{data} is missing")
    if sha256_file(data) != entry["sha256_ciphertext"]:
        raise OpsError(f"checksum mismatch for {entry['file']}. The backup is corrupt or was modified")

    notes: list[str] = []
    if kind == "app":
        warn = check_alembic(manifest, migrations_dir)
        if warn:
            notes.append(warn)
    else:
        if not expected_temporal_version:
            raise OpsError("--expected-temporal-version is required for Temporal databases")
        if expected_temporal_version != manifest["temporal_version"]:
            raise OpsError(f"temporal version mismatch: backup {manifest['temporal_version']}, expected {expected_temporal_version}")

    cipher = entry.get("cipher")
    if manifest.get("partial"):
        notes.append("partial backup set, missing: " + ", ".join(manifest.get("missing_kinds", [])) + ". Does not meet DEP-21")
    if not manifest.get("quiesce_attested"):
        notes.append("quiesce was not attested at backup time. The application and Temporal dumps may not match each other")
    if cipher == CIPHER_TEST_ONLY:
        if not allow_test_cipher:
            raise OpsError("backup uses the test-only cipher and is not a real backup")
        enc: Encryptor = TestOnlyEncryptor()
    elif cipher == CIPHER_OPENSSL:
        if not key_file:
            raise OpsError("--key-file is required to decrypt")
        key_path = check_key_file(key_file, bdir)
        verify_manifest_mac(bdir, key_path)
        enc = OpenSSLEncryptor(runner, key_path)
    else:
        raise OpsError(f"unknown cipher {cipher!r}")

    conn = Conn(host, port, user, pgpassfile, sslmode)
    server = psql(runner, conn, "postgres", "SHOW server_version")[0][0]
    if major(server) < major(entry["server_version"]):
        raise OpsError(f"target server {server} is older than the source server {entry['server_version']}")
    exists = psql(runner, conn, "postgres", f"SELECT 1 FROM pg_database WHERE datname = '{target_db}'")
    if exists:
        objects, schemas = psql(runner, conn, target_db, NON_EMPTY_SQL)[0]
        extra = psql(runner, conn, target_db, NON_RELATION_SQL)
        if not extra:
            raise OpsError(f"cannot determine whether {target_db} is empty. Nothing was changed")
        funcs, types, lobs, exts = extra[0]
        if any(int(x) for x in (objects, schemas, funcs, types, lobs, exts)):
            raise OpsError(
                f"target database {target_db} is not empty ({objects} relations, {schemas} extra schemas, {funcs} "
                f"functions, {types} types, {lobs} large objects, {exts} extensions). Nothing was changed")
    if kind == "app":  # fail before CREATE DATABASE so a failed role check strands nothing
        rows = psql(runner, conn, "postgres", ROLE_PREFLIGHT_SQL)
        exists_n, member, can_create = (rows[0] + ["f", "f", "f"])[:3] if rows else ("0", "f", "f")
        if exists_n == "0":
            raise OpsError(f"role {OWNER_ROLE} does not exist. Create the roles from the bootstrap BEFORE restoring "
                           "(docs/operations/BACKUP_ROLE_AUDIT.md). Nothing was changed")
        if member not in ("t", "true"):
            raise OpsError(f"role {user} cannot SET ROLE {OWNER_ROLE}, which owns the dumped objects. Use a role that is "
                           f"a member of {OWNER_ROLE}. Nothing was changed")
        if not exists and can_create not in ("t", "true"):
            raise OpsError(f"role {user} cannot create databases. Nothing was changed")

    staging = private_staging_dir(bdir, "restore")
    try:
        plain = staging / f"{kind}.dump"
        enc.decrypt(data, plain)
        if sha256_file(plain) != entry["sha256_plaintext"]:
            raise OpsError("decrypted dump does not match the recorded plaintext checksum (wrong key or corrupt data)")
        if not exists:
            # Owned by rf_admin for the application database, so a member role can restore: the dump hands objects
            # to rf_admin, which then needs CREATE on the new database's public schema.
            owner = f" OWNER {quote_ident(OWNER_ROLE)}" if kind == "app" else ""
            psql(runner, conn, "postgres", f"CREATE DATABASE {quote_ident(target_db)}{owner}")
        r = runner.run(["pg_restore", "--exit-on-error", *conn.args(), "--dbname", target_db, str(plain)], conn.env())
        if r.returncode != 0:
            raise OpsError(
                f"pg_restore failed: {safe_stderr(r.stderr)}. Database {target_db} may be partially "
                "populated. Drop it and start over, do not use it")
    finally:
        shutil.rmtree(staging, ignore_errors=True)

    result = {"kind": kind, "target_db": target_db, "backup_id": digest, "notes": notes,
              "count_mismatches": [], "rls_gaps": []}
    if kind == "app":
        rows = psql(runner, conn, target_db, "SELECT version_num FROM alembic_version")
        if [r[0] for r in rows] != [manifest["alembic_version"]]:
            raise OpsError("restored alembic_version differs from the manifest")
        have = collect_tenant_counts(runner, conn, target_db)
        want = manifest.get("tenant_row_counts", {})
        for table in sorted(set(have) | set(want)):
            if have.get(table, {}) != want.get(table, {}):
                result["count_mismatches"].append(table)
        result["rls_gaps"] = [r[0] for r in psql(runner, conn, target_db, RLS_CHECK_SQL)]
    return result


def instructions(result: dict) -> list[str]:
    t, kind = result["target_db"], result["kind"]
    lines = [
        f"RESTORED {kind} into new database {t} (backup {result['backup_id'][:16]}).",
        "ADMISSION STAYS CLOSED. Do not start relay, api, gateway or a full worker.",
    ]
    for n in result["notes"]:
        lines.append(f"note: {n}")
    if result["count_mismatches"]:
        lines.append("STOP: per-tenant row counts differ from the manifest in: " + ", ".join(result["count_mismatches"]))
    if result["rls_gaps"]:
        lines.append("STOP: RLS not enabled and forced on: " + ", ".join(result["rls_gaps"]))
    if kind != "app":
        lines.append("Temporal database restored. Start `temporal` only after the application restore is verified.")
        return lines
    lines += [
        "Reconcile-only mode (DEP-RB-03 restore step 4):",
        "  1. Roles existed before the restore (checked). Re-run the grant audit on " + t + " (docs/operations/BACKUP_ROLE_AUDIT.md).",
        "  2. Start `temporal`, then ONE worker serving only the rf-workflow and rf-read task queues. No rf-write or",
        "     rf-model worker. Writes and model dispatch stay disabled. relay and api stay stopped, admission closed.",
        "  3. Run each query in docs/runbooks/RESTORE_RECONCILE_ONLY.md against " + t + " (also printed by --print-checks).",
        "  4. Re-apply erasure and retention requests recorded after the backup time by hand and record them (RET-10).",
        "  5. Write the reconciliation report. Then write an authorization file and run scripts/ops/reopen_gate.py.",
        "  6. Only when reopen_gate.py exits 0: relay, then full worker, then gateway, api, proxy.",
    ]
    return lines


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--backup-dir")
    p.add_argument("--kind", choices=KINDS)
    p.add_argument("--target-db")
    p.add_argument("--host")
    p.add_argument("--port", default="5432")
    p.add_argument("--user", help="restore role (not a service role, not rf_backup)")
    p.add_argument("--pgpassfile")
    p.add_argument("--key-file")
    p.add_argument("--expected-temporal-version", help="required for temporal kinds")
    p.add_argument("--expected-manifest-sha256", help="digest recorded off-host at backup time")
    p.add_argument("--allow-unpinned-manifest", action="store_true",
                   help="drill only: skip the off-host manifest digest requirement")
    p.add_argument("--sslmode", help="libpq sslmode. Default verify-full for network hosts, none for unix sockets")
    p.add_argument("--i-understand-destructive", action="store_true")
    p.add_argument("--print-checks", action="store_true", help="print the post-restore SQL checks and exit")
    return p


def main(argv: Optional[list[str]] = None) -> int:
    a = build_parser().parse_args(argv)
    if a.print_checks:
        for name, why, sql in CHECKS:
            emit(f"-- {name}: {why}\n{sql};\n")
        return 0
    for req in ("backup_dir", "kind", "target_db", "host", "user"):
        if not getattr(a, req):
            emit(f"REFUSED: --{req.replace('_', '-')} is required")
            return 2
    try:
        result = run_restore(
            backup_dir=a.backup_dir, kind=a.kind, target_db=a.target_db, host=a.host, port=a.port, user=a.user,
            pgpassfile=a.pgpassfile, key_file=a.key_file, destructive_ack=a.i_understand_destructive,
            runner=SubprocessRunner(), expected_temporal_version=a.expected_temporal_version,
            expected_manifest_sha256=a.expected_manifest_sha256,
            allow_unpinned_manifest=a.allow_unpinned_manifest, sslmode=a.sslmode,
        )
    except OpsError as e:
        emit(f"REFUSED: {e}")
        return 2
    for line in instructions(result):
        emit(line)
    return 3 if result["count_mismatches"] or result["rls_gaps"] else 0


if __name__ == "__main__":
    sys.exit(main())
