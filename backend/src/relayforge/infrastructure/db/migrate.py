"""Programmatic access to the Alembic revisions under backend/migrations (DATA-MIG-01, DATA-MIG-02).

Only the one-shot migration job calls this, with rf_admin credentials. Services never migrate on startup.
"""
import os
from pathlib import Path

from alembic import command
from alembic.config import Config

# src/relayforge/infrastructure/db/migrate.py -> backend/
_BACKEND_DIR = Path(os.environ.get("RELAYFORGE_BACKEND_DIR") or Path(__file__).resolve().parents[4])


def alembic_config(dsn: str) -> Config:
    cfg = Config(str(_BACKEND_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(_BACKEND_DIR / "migrations"))
    cfg.attributes["dsn"] = dsn
    return cfg


def upgrade(dsn: str, revision: str = "head") -> None:
    command.upgrade(alembic_config(dsn), revision)


def downgrade(dsn: str, revision: str) -> None:
    command.downgrade(alembic_config(dsn), revision)
