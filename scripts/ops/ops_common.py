"""Shared helpers for the backup and restore tooling (TASK-47, DEP-RB-03, DEP-21).

Stdlib only. Every external program (psql, pg_dump, pg_restore, openssl) runs through a Runner, so the
validation logic can be tested with a fake runner. Credentials never appear on a command line: the only
credential handed to a child process is the path of a libpq password file in PGPASSFILE.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Optional, Sequence

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "scripts" / "ci"))
from redact_logs import redact as _redact_text  # noqa: E402

MANIFEST_NAME = "manifest.json"
MANIFEST_DIGEST_NAME = "manifest.json.sha256"
MANIFEST_MAC_NAME = "manifest.json.hmac"
MANIFEST_FORMAT = 1
KINDS = ("app", "temporal", "temporal_visibility")
CIPHER_OPENSSL = "openssl-aes-256-cbc-pbkdf2"
CIPHER_TEST_ONLY = "none-test-only"
PBKDF2_ITER = 600000

# Roles that must never take a backup: the owner/migration role, the service roles and the superuser.
# `temporal` and `temporal_schema` are the live Temporal service and schema roles (deploy/postgres/01-roles.sh).
# A Temporal dump needs a dedicated read-only role passed as --temporal-user.
DENIED_BACKUP_ROLES = frozenset({"rf_admin", "rf_api", "rf_worker", "rf_relay", "rf_grader", "postgres",
                                 "temporal", "temporal_schema"})
# Roles that must never be used to restore: the service roles, the live Temporal service role and the backup role.
# rf_admin and postgres stay allowed on purpose: the dump names rf_admin as owner and Compose makes rf_admin the
# cluster superuser (see docs/operations/REVIEW_RESPONSE.md, C-13).
DENIED_RESTORE_ROLES = frozenset({"rf_api", "rf_worker", "rf_relay", "rf_grader", "rf_backup", "temporal"})
SSLMODES = frozenset({"disable", "allow", "prefer", "require", "verify-ca", "verify-full"})
PROTECTED_DB_NAMES = frozenset({"postgres", "template0", "template1"})

# Paths that vanish on reboot or are memory backed. Overridable in tests only.
EPHEMERAL_PREFIXES: tuple[str, ...] = ("/tmp", "/var/tmp", "/dev/shm", "/run", "/var/run")
EPHEMERAL_FSTYPES = frozenset({"tmpfs", "ramfs", "devtmpfs"})

IDENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,62}$")
_URL_USERINFO = re.compile(r"(?i)\b([a-z][a-z0-9+.-]*://)[^/\s:@]+:[^/\s@]+@")


class OpsError(Exception):
    """A refusal or failure. The message is already safe to print."""


# Defence in depth on top of scripts/ci/redact_logs.py. The tools do not print these today.
_EXTRA_PATTERNS = (
    (re.compile(r"(?i)\b(PGPASSWORD\s*=\s*)\S+"), r"\1[REDACTED]"),
    (re.compile(r"(?i)\b(PASSWORD\s+)'[^']*'"), r"\1'[REDACTED]'"),
    (re.compile(r"(?i)(-pass(?:in|out)?\s+(?:pass|env|file|fd):)\S+"), r"\1[REDACTED]"),
    (re.compile(r"(?m)^([^\s:#]+:\d+|\*):([^\s:]+|\*):([^\s:]+):\S+$"), r"\1:\2:\3:[REDACTED]"),
    (re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?(?:-----END [A-Z ]*PRIVATE KEY-----|\Z)", re.S), "[REDACTED]"),
)


def redact(text: str) -> str:
    text = _URL_USERINFO.sub(r"\1[REDACTED]@", _redact_text(text))
    for rx, repl in _EXTRA_PATTERNS:
        text = rx.sub(repl, text)
    return text


def safe_stderr(text: str, limit: int = 500) -> str:
    """Child-program stderr for messages. Drops DETAIL and CONTEXT lines, which can quote table rows."""
    keep = [ln for ln in text.strip().splitlines() if not re.match(r"\s*(DETAIL|CONTEXT|STATEMENT):", ln)]
    return redact("\n".join(keep))[:limit]


def emit(message: str = "") -> None:
    """The only way the tools write to stdout. Everything passes through the redactor."""
    print(redact(message))


@dataclass(frozen=True)
class Result:
    returncode: int
    stdout: str = ""
    stderr: str = ""


class Runner:
    def run(self, argv: Sequence[str], env: Optional[dict] = None) -> Result:  # pragma: no cover - interface
        raise NotImplementedError


# Only these variables are inherited by child processes. PGPASSWORD, PGSERVICE, PGOPTIONS, tokens and the rest of the
# parent environment are dropped, so they cannot override --no-password or PGPASSFILE.
CHILD_ENV_ALLOWLIST = ("PATH", "HOME", "LANG", "LC_ALL", "TMPDIR", "SYSTEMROOT")


class SubprocessRunner(Runner):
    def run(self, argv: Sequence[str], env: Optional[dict] = None) -> Result:
        full_env = {k: os.environ[k] for k in CHILD_ENV_ALLOWLIST if k in os.environ}
        full_env.update(env or {})
        try:
            p = subprocess.run(list(argv), capture_output=True, text=True, env=full_env, check=False)
        except FileNotFoundError:
            return Result(127, "", f"{argv[0]}: program not found")
        return Result(p.returncode, p.stdout, p.stderr)


def default_sslmode(host: str) -> Optional[str]:
    """Unix sockets need no TLS. Any network host defaults to verify-full (SEC-44, SEC-57)."""
    return None if host.startswith("/") else "verify-full"


def check_sslmode(mode: Optional[str]) -> Optional[str]:
    if mode is not None and mode not in SSLMODES:
        raise OpsError(f"--sslmode {mode!r} is not one of {', '.join(sorted(SSLMODES))}")
    return mode


@dataclass(frozen=True)
class Conn:
    host: str
    port: str
    user: str
    pgpassfile: Optional[str] = None
    sslmode: Optional[str] = None

    def args(self) -> list[str]:
        return ["--host", self.host, "--port", str(self.port), "--username", self.user, "--no-password"]

    def env(self) -> dict:
        env = {"PGCONNECT_TIMEOUT": "10"}
        if self.pgpassfile:
            env["PGPASSFILE"] = self.pgpassfile
        mode = self.sslmode or default_sslmode(self.host)
        if mode:
            env["PGSSLMODE"] = mode
        return env


def psql(runner: Runner, conn: Conn, dbname: str, sql: str) -> list[list[str]]:
    """Run one statement, return rows as lists of strings (unaligned, `|` separated)."""
    argv = ["psql", "-X", "-At", "-F", "|", "-v", "ON_ERROR_STOP=1", *conn.args(), "--dbname", dbname, "-c", sql]
    r = runner.run(argv, conn.env())
    if r.returncode != 0:
        raise OpsError(f"psql failed on database {dbname}: {safe_stderr(r.stderr)}")
    return [line.split("|") for line in r.stdout.splitlines() if line != ""]


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def ident(value: str, what: str) -> str:
    if not IDENT.match(value or ""):
        raise OpsError(f"{what} {value!r} is not a plain identifier ([A-Za-z_][A-Za-z0-9_]*, at most 63 characters)")
    return value


def quote_ident(value: str) -> str:
    return '"' + ident(value, "identifier") + '"'


def read_mounts() -> str:
    try:
        return Path("/proc/self/mounts").read_text(encoding="utf-8")
    except OSError:
        return ""


def _inside(path: Path, parent: Path) -> bool:
    try:
        path.relative_to(parent)
        return True
    except ValueError:
        return False


def check_durable_location(path: str | Path, what: str, *, repo_root: Path = REPO_ROOT) -> Path:
    """Resolve `path` and refuse repository, git work tree and ephemeral locations."""
    p = Path(path).expanduser().resolve()
    if _inside(p, repo_root.resolve()):
        raise OpsError(f"{what} {p} is inside the repository. Backups and keys must live outside it")
    for parent in [p, *p.parents]:
        if (parent / ".git").exists():
            raise OpsError(f"{what} {p} is inside a git work tree ({parent})")
    for prefix in EPHEMERAL_PREFIXES:
        if _inside(p, Path(prefix)):
            raise OpsError(f"{what} {p} is under {prefix}, which is ephemeral or memory backed")
    best = ("", "")
    for line in read_mounts().splitlines():
        parts = line.split()
        if len(parts) >= 3 and _inside(p, Path(parts[1])) and len(parts[1]) >= len(best[0]):
            best = (parts[1], parts[2])
    if best[1] in EPHEMERAL_FSTYPES:
        raise OpsError(f"{what} {p} is on a {best[1]} mount ({best[0]}), which is ephemeral")
    return p


def check_key_file(key_file: str | Path, out_dir: Path) -> Path:
    p = Path(key_file)
    if not p.is_file():
        raise OpsError(f"key file {p} does not exist or is not a regular file")
    rp = p.resolve()
    if _inside(rp, REPO_ROOT.resolve()):
        raise OpsError(f"key file {rp} is inside the repository")
    if _inside(rp, out_dir.resolve()):
        raise OpsError("key file must not be stored in the backup output directory")
    mode = rp.stat().st_mode & 0o777
    if mode & 0o077:
        raise OpsError(f"key file {rp} has mode {mode:o}. It must not be readable by group or others (use 0600)")
    if rp.stat().st_size < 32:
        raise OpsError(f"key file {rp} is shorter than 32 bytes")
    return rp


def check_pgpassfile(path: Optional[str]) -> Optional[str]:
    """A libpq password file must be a regular file outside the repository, readable only by its owner."""
    if not path:
        return None
    p = Path(path)
    if not p.is_file():
        raise OpsError(f"password file {p} does not exist or is not a regular file")
    rp = p.resolve()
    if _inside(rp, REPO_ROOT.resolve()):
        raise OpsError(f"password file {rp} is inside the repository")
    mode = rp.stat().st_mode & 0o777
    if mode & 0o077:
        raise OpsError(f"password file {rp} has mode {mode:o}. It must not be readable by group or others (use 0600)")
    return str(rp)


def private_staging_dir(out_dir: Path, what: str) -> Path:
    """A new 0700 directory for plaintext dumps, never inside the backup target and never in the repository."""
    d = Path(tempfile.mkdtemp(prefix="rf-ops-staging-")).resolve()
    if _inside(d, out_dir.resolve()) or _inside(d, REPO_ROOT.resolve()):
        os.rmdir(d)
        raise OpsError(f"{what} staging directory {d} is inside the backup target or the repository. Set TMPDIR elsewhere")
    return d


def check_role(role: str, denied: frozenset[str], purpose: str) -> str:
    ident(role, "database user")
    if role.lower() in denied:
        raise OpsError(f"role {role} must not be used for {purpose}")
    return role


# ---------------------------------------------------------------------------------- encryption
class Encryptor:
    cipher = ""

    def encrypt(self, src: Path, dst: Path) -> None:  # pragma: no cover - interface
        raise NotImplementedError

    def decrypt(self, src: Path, dst: Path) -> None:  # pragma: no cover - interface
        raise NotImplementedError


class OpenSSLEncryptor(Encryptor):
    """AES-256-CBC with PBKDF2 through the openssl CLI. The key is read from a file by openssl itself."""

    cipher = CIPHER_OPENSSL

    def __init__(self, runner: Runner, key_file: Path):
        self.runner, self.key_file = runner, key_file

    def _base(self, decrypt: bool) -> list[str]:
        return ["openssl", "enc", *(["-d"] if decrypt else []), "-aes-256-cbc", "-pbkdf2", "-iter", str(PBKDF2_ITER),
                "-salt", "-pass", f"file:{self.key_file}"]

    def _go(self, src: Path, dst: Path, decrypt: bool) -> None:
        r = self.runner.run([*self._base(decrypt), "-in", str(src), "-out", str(dst)])
        if r.returncode != 0:
            raise OpsError(f"openssl {'decrypt' if decrypt else 'encrypt'} failed: {redact(r.stderr.strip())[:300]}")

    def encrypt(self, src: Path, dst: Path) -> None:
        self._go(src, dst, False)

    def decrypt(self, src: Path, dst: Path) -> None:
        self._go(src, dst, True)


class TestOnlyEncryptor(Encryptor):
    """Copies bytes unchanged. Exists only so the PostgreSQL round trip can run where no openssl exists.

    The manifest records cipher `none-test-only`, and restore refuses it unless the caller opts in.
    """

    cipher = CIPHER_TEST_ONLY

    def encrypt(self, src: Path, dst: Path) -> None:
        dst.write_bytes(src.read_bytes())

    def decrypt(self, src: Path, dst: Path) -> None:
        dst.write_bytes(src.read_bytes())


# ---------------------------------------------------------------------------------- tenant counts
def tenant_count_sql(tables: list[str]) -> str:
    parts = ["SELECT 'tenants', id::text, 1 FROM tenants"]
    for t in tables:
        parts.append(f"SELECT '{ident(t, 'table')}', tenant_id::text, count(*) FROM {quote_ident(t)} GROUP BY tenant_id")
    return " UNION ALL ".join(parts) + " ORDER BY 1, 2"


TENANT_TABLES_SQL = (
    "SELECT c.table_name FROM information_schema.columns c "
    "JOIN information_schema.tables t ON t.table_schema = c.table_schema AND t.table_name = c.table_name "
    "WHERE c.table_schema = 'public' AND c.column_name = 'tenant_id' AND t.table_type = 'BASE TABLE' "
    "ORDER BY c.table_name"
)


def collect_tenant_counts(runner: Runner, conn: Conn, dbname: str) -> dict:
    """{table: {tenant_id: row_count}}. Needs a role that bypasses RLS, otherwise every count is zero."""
    tables = [r[0] for r in psql(runner, conn, dbname, TENANT_TABLES_SQL)]
    out: dict[str, dict[str, int]] = {}
    for table, tenant, n in psql(runner, conn, dbname, tenant_count_sql(tables)):
        out.setdefault(table, {})[tenant] = int(n)
    return out


WATERMARK_SQL = (
    "SELECT 'tenant_event_seq', id::text, last_event_sequence::text FROM tenants "
    "UNION ALL SELECT 'outbox_state', state, count(*)::text FROM outbox GROUP BY state "
    "UNION ALL SELECT 'outbox_max_ordinal', 'all', coalesce(max(ordinal), 0)::text FROM outbox ORDER BY 1, 2"
)


def collect_watermarks(runner: Runner, conn: Conn, dbname: str) -> dict:
    out: dict[str, dict[str, str]] = {}
    for kind, key, val in psql(runner, conn, dbname, WATERMARK_SQL):
        out.setdefault(kind, {})[key] = val
    return out


# ---------------------------------------------------------------------------------- manifest
def load_manifest(backup_dir: Path) -> tuple[dict, str]:
    mp = backup_dir / MANIFEST_NAME
    if not mp.is_file():
        raise OpsError(f"{mp} not found")
    digest = sha256_file(mp)
    side = backup_dir / MANIFEST_DIGEST_NAME
    if not side.is_file():
        raise OpsError(f"{MANIFEST_DIGEST_NAME} is missing. A manifest without its digest sidecar is not accepted")
    if side.read_text(encoding="utf-8").split()[:1] != [digest]:
        raise OpsError("manifest digest does not match manifest.json.sha256 (manifest was modified)")
    try:
        return json.loads(mp.read_text(encoding="utf-8")), digest
    except json.JSONDecodeError as e:
        raise OpsError(f"manifest is not valid JSON: {e}") from None


def manifest_mac(key_file: Path, manifest_bytes: bytes) -> str:
    """HMAC-SHA256 of the manifest under a key derived from the backup key file.

    Binds the manifest (and through it the ciphertext checksums and expires_utc) to the key holder, so someone
    with write access to the backup directory but not the key cannot extend expiry or swap a dump.
    """
    key = hashlib.sha256(b"rf-manifest-mac-v1\0" + Path(key_file).read_bytes()).digest()
    return hmac.new(key, manifest_bytes, hashlib.sha256).hexdigest()


def verify_manifest_mac(backup_dir: Path, key_file: Path) -> None:
    mac_path = backup_dir / MANIFEST_MAC_NAME
    if not mac_path.is_file():
        raise OpsError(f"{MANIFEST_MAC_NAME} is missing. The manifest is not authenticated")
    expected = manifest_mac(key_file, (backup_dir / MANIFEST_NAME).read_bytes())
    got = (mac_path.read_text(encoding="utf-8").split() or [""])[0]
    if not hmac.compare_digest(expected, got):
        raise OpsError("manifest authentication failed (wrong key or manifest modified)")


def alembic_chain(migrations_dir: Path) -> list[str]:
    """Revision ids from base to head, read from the version files without importing alembic."""
    rev_re = re.compile(r'^revision\s*=\s*"([^"]+)"', re.M)
    down_re = re.compile(r'^down_revision\s*=\s*(?:"([^"]+)"|None)', re.M)
    down_of: dict[str, Optional[str]] = {}
    for f in sorted(migrations_dir.glob("*.py")):
        text = f.read_text(encoding="utf-8")
        r, d = rev_re.search(text), down_re.search(text)
        if r:
            down_of[r.group(1)] = d.group(1) if d else None
    children = {v: k for k, v in down_of.items() if v}
    roots = [k for k, v in down_of.items() if v is None]
    if len(roots) != 1:
        raise OpsError(f"cannot determine a single alembic chain in {migrations_dir}")
    chain = [roots[0]]
    while chain[-1] in children:
        chain.append(children[chain[-1]])
    return chain

