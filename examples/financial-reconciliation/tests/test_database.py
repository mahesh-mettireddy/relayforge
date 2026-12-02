import csv
from decimal import Decimal

import psycopg
import pytest

from conftest import DATA_DIR, DB_DIR, ExampleDb

LEDGER = DATA_DIR / "ledger_2026-12-01.csv"


def connect(db: ExampleDb, user: str) -> psycopg.Connection:
    return psycopg.connect(db.conninfo(user), autocommit=True)


def test_seed_equals_the_frozen_ledger_snapshot(example_db: ExampleDb) -> None:
    with connect(example_db, "postgres") as conn:
        rows = conn.execute(
            "SELECT trade_ref, account_id, business_date::text, amount, currency, revision FROM ledger_entries ORDER BY entry_id"
        ).fetchall()
    with LEDGER.open(newline="") as f:
        expected = [(r["trade_ref"], r["account_id"], r["business_date"], Decimal(r["amount"]), r["currency"],
                     int(r["revision"])) for r in csv.DictReader(f)]
    assert rows == expected


def test_reader_can_query_the_approved_view(example_db: ExampleDb) -> None:
    with connect(example_db, "example_reader") as conn:
        n = conn.execute("SELECT count(*) FROM settlement_ledger_v WHERE business_date = %s", ("2026-12-01",)).fetchone()
    assert n is not None and n[0] == 197


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT * FROM ledger_entries",
        "SELECT internal_note FROM settlement_ledger_v",
        "INSERT INTO settlement_ledger_v (trade_ref) VALUES ('x')",
        "UPDATE settlement_ledger_v SET amount = 0",
        "DELETE FROM settlement_ledger_v",
        "CREATE TABLE public.t (x int)",
        "DROP VIEW settlement_ledger_v",
        "TRUNCATE ledger_entries",
    ],
)
def test_reader_cannot_read_raw_data_or_write(example_db: ExampleDb, sql: str) -> None:
    with connect(example_db, "example_reader") as conn, pytest.raises(psycopg.errors.Error):
        conn.execute(sql)  # type: ignore[arg-type]


def test_reader_cannot_turn_off_read_only_mode_to_write(example_db: ExampleDb) -> None:
    with connect(example_db, "example_reader") as conn:
        conn.execute("SET default_transaction_read_only = off")
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            conn.execute("UPDATE ledger_entries SET amount = 0")


def test_reader_has_a_statement_timeout(example_db: ExampleDb) -> None:
    with connect(example_db, "example_reader") as conn:
        row = conn.execute("SHOW statement_timeout").fetchone()
    assert row is not None and row[0] == "5s"
    with connect(example_db, "example_reader") as conn:
        conn.execute("SET statement_timeout = '100ms'")
        with pytest.raises(psycopg.errors.QueryCanceled):
            conn.execute("SELECT pg_sleep(2)")


def test_reader_is_not_a_superuser_and_cannot_create_roles(example_db: ExampleDb) -> None:
    with connect(example_db, "postgres") as conn:
        row = conn.execute(
            "SELECT rolsuper, rolcreaterole, rolcreatedb, rolreplication FROM pg_roles WHERE rolname = 'example_reader'"
        ).fetchone()
    assert row == (False, False, False, False)


def test_revision_helper_bumps_revision_seven_to_eight(example_db: ExampleDb) -> None:
    with connect(example_db, "postgres") as conn:
        ref, amount = conn.execute("SELECT trade_ref, amount FROM ledger_entries WHERE revision = 7").fetchone()  # type: ignore[misc]
    out = example_db.run_psql("-v", f"trade_ref={ref}", "-v", "amount=1.23", "-At", "-f", str(DB_DIR / "revise_amount.sql"))
    assert f"{ref}|1.23|" in out and out.splitlines()[0].endswith("|8")
    assert amount != Decimal("1.23")
