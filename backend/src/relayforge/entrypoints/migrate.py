"""Composition root of the migrate process (D-A04). Binds concrete adapters to ports.

Run-to-completion job (DATA-MIG-02): connects as rf_admin through RELAYFORGE_MIGRATE_DSN, holds a
PostgreSQL advisory lock, applies all revisions and exits. Exit code 0 means the schema is at head.
"""
import os
import sys

from relayforge.infrastructure.db.migrate import upgrade


def main() -> int:
    dsn = os.environ.get("RELAYFORGE_MIGRATE_DSN")
    if not dsn:
        sys.stderr.write("RELAYFORGE_MIGRATE_DSN is not set\n")
        return 2
    upgrade(dsn)
    return 0


if __name__ == "__main__":
    sys.exit(main())
