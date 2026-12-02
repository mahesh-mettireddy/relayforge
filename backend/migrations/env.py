"""Alembic environment for the one-shot migration job (DATA-MIG-01, DATA-MIG-02).

Connects as rf_admin, takes a PostgreSQL advisory lock so two jobs cannot run together, and runs
all revisions in one transaction. Schema objects are plain SQL, so there is no autogenerate metadata.
"""
import os

from alembic import context
from psycopg.conninfo import conninfo_to_dict
from sqlalchemy import create_engine, text
from sqlalchemy.engine import URL
from sqlalchemy.pool import NullPool

config = context.config

# Constant key of the migration advisory lock (DATA-MIG-02).
MIGRATION_LOCK_KEY = 7_262_018_001


def _url() -> URL | str:
    dsn = config.attributes.get("dsn") or os.environ.get("RELAYFORGE_MIGRATE_DSN")
    if not dsn:
        raise RuntimeError("RELAYFORGE_MIGRATE_DSN is not set")
    if "://" in dsn:  # URL form
        return dsn.replace("postgresql://", "postgresql+psycopg://", 1)
    d = conninfo_to_dict(dsn)  # libpq key/value form
    return URL.create(
        "postgresql+psycopg", username=d.get("user"), password=d.get("password"), host=d.get("host"),
        port=int(d["port"]) if d.get("port") else None, database=d.get("dbname"),
    )


def run_migrations_online() -> None:
    engine = create_engine(_url(), poolclass=NullPool)
    with engine.connect() as connection:
        connection.execute(text("SELECT pg_advisory_lock(:k)"), {"k": MIGRATION_LOCK_KEY})
        connection.commit()
        try:
            context.configure(connection=connection, target_metadata=None, transaction_per_migration=False)
            with context.begin_transaction():
                context.run_migrations()
        finally:
            connection.rollback()
            connection.execute(text("SELECT pg_advisory_unlock(:k)"), {"k": MIGRATION_LOCK_KEY})
            connection.commit()
    engine.dispose()


if context.is_offline_mode():
    raise RuntimeError("offline migrations are not supported: the revisions contain DO blocks and grants")
run_migrations_online()
