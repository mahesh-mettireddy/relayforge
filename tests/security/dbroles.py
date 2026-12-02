"""Shared role lifecycle for every suite that builds a scratch database on a real PostgreSQL cluster.

The roles rf_api, rf_worker, rf_relay, rf_grader, rf_admin and rf_backup are cluster-wide, and the migrations grant
to them by name. Every conftest used to run its own `ALTER ROLE ... PASSWORD`, so the second suite in one pytest
process invalidated the connection strings of the first one under scram password authentication ("password
authentication failed for user rf_admin"). This module sets each password once per process and hands the same
credentials to every caller. Passwords are random per process, never written to disk and never hardcoded.
Roles are not dropped at teardown: a drop would race with scratch databases that are still alive.
"""
import secrets

import psycopg
from psycopg import conninfo, sql

ROLES = ["rf_api", "rf_worker", "rf_relay", "rf_grader", "rf_admin", "rf_backup"]
BYPASS = {"rf_admin", "rf_backup"}

_passwords: dict[str, str] = {}


def ensure_roles(super_dsn: str) -> dict[str, str]:
    """Create the roles on first use in this process and return their passwords. Later calls change nothing."""
    if _passwords:
        return dict(_passwords)
    pw = {r: secrets.token_urlsafe(24) for r in ROLES}
    with psycopg.connect(super_dsn, autocommit=True) as c:
        for r in ROLES:
            exists = c.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (r,)).fetchone()
            bypass = "BYPASSRLS" if r in BYPASS else "NOBYPASSRLS"
            c.execute(
                sql.SQL(
                    ("ALTER" if exists else "CREATE")
                    + " ROLE {} LOGIN NOSUPERUSER {} NOCREATEDB NOCREATEROLE PASSWORD {}"
                ).format(sql.Identifier(r), sql.SQL(bypass), sql.Literal(pw[r]))
            )
    _passwords.update(pw)
    return dict(pw)


def create_database(super_dsn: str, prefix: str, name: str) -> dict[str, str]:
    """Create scratch database `name` owned by rf_admin and return one DSN per role."""
    pw = ensure_roles(super_dsn)
    with psycopg.connect(super_dsn, autocommit=True) as c:
        c.execute(sql.SQL("CREATE DATABASE {} OWNER rf_admin").format(sql.Identifier(name)))
    return {r: conninfo.make_conninfo(super_dsn, dbname=name, user=r, password=pw[r]) for r in pw}
