"""RF-B01 / A-03: budget reservations are keyed, so duplicate or concurrent delivery charges once (DSP-13, INV-17).

Runs the real `run_db` functions as rf_worker against the production schema. A reservation is identified by
(tenant, run, logical key, kind); the key is a step or retry ID, never a counter.
"""
import threading
from decimal import Decimal

import psycopg
import pytest
from dbseed import ins
from psycopg import errors

from relayforge.domain.errors import StateConflict
from relayforge.infrastructure.db.tenant_context import tenant_transaction
from relayforge.worker.activities import run_db


def _worker(env):
    return psycopg.connect(env.dsn["rf_worker"])


def _budget(env, s, kind):
    row = env.admin.execute(
        "SELECT reserved, consumed, unknown_usage_charged FROM run_budgets WHERE tenant_id = %s AND run_id = %s AND kind = %s",
        (s.tenant, s.run, kind)).fetchone()
    return tuple(Decimal(v) for v in row)


def _rows(env, s, kind):
    return env.admin.execute(
        "SELECT reservation_key, amount, state, charged, unknown_usage FROM budget_reservations "
        "WHERE tenant_id = %s AND run_id = %s AND kind = %s ORDER BY reservation_key", (s.tenant, s.run, kind)).fetchall()


@pytest.fixture()
def tenant(env, fresh):
    with psycopg.connect(env.dsn["rf_admin"]) as c:
        for kind, limit in (("STEPS", 5), ("OUTPUT_BYTES", 1000), ("MODEL_CALLS", 5)):
            ins(c, "run_budgets", tenant_id=fresh.tenant, run_id=fresh.run, kind=kind, limit_value=limit)
        c.commit()
    return fresh


def _reserve(env, s, kind, amount, key):
    with _worker(env) as conn, tenant_transaction(conn, s.tenant):
        return run_db.reserve_budget(conn, s.tenant, s.run, kind, amount, key)


def _settle(env, s, kind, key, actual, unknown=False):
    with _worker(env) as conn, tenant_transaction(conn, s.tenant):
        run_db.settle_budget(conn, s.tenant, s.run, kind, key, actual, unknown=unknown)


def test_a_repeated_reservation_with_the_same_key_charges_once(env, tenant):
    assert [_reserve(env, tenant, "STEPS", 1, "step:a") for _ in range(3)] == [True, True, True]
    assert _budget(env, tenant, "STEPS") == (1, 0, 0)
    assert _rows(env, tenant, "STEPS") == [("step:a", 1, "RESERVED", None, False)]


def test_two_keys_charge_twice_and_the_limit_still_refuses(env, tenant):
    for n in range(5):
        assert _reserve(env, tenant, "STEPS", 1, f"step:{n}") is True
    assert _reserve(env, tenant, "STEPS", 1, "step:over") is False
    assert _budget(env, tenant, "STEPS") == (5, 0, 0)
    assert len(_rows(env, tenant, "STEPS")) == 5, "a refused reservation leaves no row behind"
    assert _reserve(env, tenant, "STEPS", 1, "step:0") is True, "a key that already holds a reservation is still honoured"


def test_a_key_reused_with_another_amount_is_a_defect(env, tenant):
    assert _reserve(env, tenant, "OUTPUT_BYTES", 10, "step:x") is True
    with pytest.raises(StateConflict):
        _reserve(env, tenant, "OUTPUT_BYTES", 11, "step:x")
    assert _budget(env, tenant, "OUTPUT_BYTES") == (10, 0, 0)


def test_concurrent_deliveries_of_one_logical_reservation_charge_once(env, tenant):
    workers = 8
    barrier = threading.Barrier(workers)
    results: list[object] = []

    def deliver() -> None:
        try:
            with _worker(env) as conn, tenant_transaction(conn, tenant.tenant):
                barrier.wait(timeout=20)
                results.append(run_db.reserve_budget(conn, tenant.tenant, tenant.run, "STEPS", 1, "step:same"))
        except BaseException as exc:  # noqa: BLE001
            results.append(exc)

    threads = [threading.Thread(target=deliver) for _ in range(workers)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=60)
    assert results == [True] * workers
    assert _budget(env, tenant, "STEPS") == (1, 0, 0)
    assert len(_rows(env, tenant, "STEPS")) == 1


def test_a_duplicate_settlement_charges_once(env, tenant):
    assert _reserve(env, tenant, "STEPS", 1, "step:s")
    _settle(env, tenant, "STEPS", "step:s", 1)
    _settle(env, tenant, "STEPS", "step:s", 1)
    _settle(env, tenant, "STEPS", "step:s", 7)  # a replay never changes the recorded charge
    assert _budget(env, tenant, "STEPS") == (0, 1, 0)
    assert _rows(env, tenant, "STEPS") == [("step:s", 1, "SETTLED", 1, False)]
    assert _reserve(env, tenant, "STEPS", 1, "step:s") is True, "a replayed reserve after settlement does not reserve again"
    assert _budget(env, tenant, "STEPS") == (0, 1, 0)


def test_usage_that_was_never_reserved_is_charged_once_under_its_key(env, tenant):
    _settle(env, tenant, "OUTPUT_BYTES", "step:o", 120)
    _settle(env, tenant, "OUTPUT_BYTES", "step:o", 120)
    assert _budget(env, tenant, "OUTPUT_BYTES") == (0, 120, 0)


def test_a_crash_between_reserve_and_settle_recovers_on_retry(env, tenant):
    assert _reserve(env, tenant, "MODEL_CALLS", 1, "step:c")  # committed, then the worker dies
    assert _budget(env, tenant, "MODEL_CALLS") == (1, 0, 0)
    assert _reserve(env, tenant, "MODEL_CALLS", 1, "step:c")  # the retry presents the same logical key
    assert _budget(env, tenant, "MODEL_CALLS") == (1, 0, 0), "the retry did not reserve a second time"
    _settle(env, tenant, "MODEL_CALLS", "step:c", 1)
    assert _budget(env, tenant, "MODEL_CALLS") == (0, 1, 0)


def test_a_reservation_left_open_when_the_run_ends_is_charged_as_unknown_usage(env, tenant):
    assert _reserve(env, tenant, "STEPS", 2, "step:z")
    with _worker(env) as conn, tenant_transaction(conn, tenant.tenant):
        assert run_db.settle_open_reservations(conn, tenant.tenant, tenant.run) == 1
    assert _budget(env, tenant, "STEPS") == (0, 2, 2)
    assert _rows(env, tenant, "STEPS") == [("step:z", 2, "SETTLED", 2, True)]
    with _worker(env) as conn, tenant_transaction(conn, tenant.tenant):
        assert run_db.settle_open_reservations(conn, tenant.tenant, tenant.run) == 0, "recovery is idempotent"
    assert _budget(env, tenant, "STEPS") == (0, 2, 2)


@pytest.mark.parametrize(("actual", "charged"), [(0, 5), (3, 5), (9, 9)])
def test_unknown_usage_settles_at_least_at_the_reserved_amount_never_zero(env, tenant, actual, charged):
    assert _reserve(env, tenant, "OUTPUT_BYTES", 5, "step:u")
    _settle(env, tenant, "OUTPUT_BYTES", "step:u", actual, unknown=True)
    assert _budget(env, tenant, "OUTPUT_BYTES") == (0, charged, charged)


def test_unknown_usage_without_a_reservation_charges_what_the_caller_names(env, tenant):
    _settle(env, tenant, "OUTPUT_BYTES", "step:n", 40, unknown=True)
    assert _budget(env, tenant, "OUTPUT_BYTES") == (0, 40, 40)


def test_a_missing_budget_row_refuses_and_a_settlement_is_a_no_op(env, tenant):
    assert _reserve(env, tenant, "TOOL_CALLS", 1, "step:m") is False
    _settle(env, tenant, "TOOL_CALLS", "step:m", 1)
    assert _rows(env, tenant, "TOOL_CALLS") == []


def test_the_ledger_is_final_once_settled_and_the_worker_cannot_delete_or_rewrite_it(env, tenant):
    assert _reserve(env, tenant, "STEPS", 1, "step:f")
    _settle(env, tenant, "STEPS", "step:f", 1)
    with _worker(env) as conn, tenant_transaction(conn, tenant.tenant):
        with pytest.raises(errors.IntegrityConstraintViolation):
            conn.execute("UPDATE budget_reservations SET charged = 0 WHERE tenant_id = %s", (tenant.tenant,))
    with _worker(env) as conn, tenant_transaction(conn, tenant.tenant):
        with pytest.raises(errors.InsufficientPrivilege):
            conn.execute("DELETE FROM budget_reservations WHERE tenant_id = %s", (tenant.tenant,))
    with psycopg.connect(env.dsn["rf_api"]) as conn, tenant_transaction(conn, tenant.tenant):
        with pytest.raises(errors.InsufficientPrivilege):
            conn.execute("INSERT INTO budget_reservations (tenant_id, run_id, reservation_key, kind, amount, state) "
                         "VALUES (%s, %s, 'k', 'STEPS', 1, 'RESERVED')", (tenant.tenant, tenant.run))


def test_a_reservation_key_must_look_like_an_identifier(env, tenant):
    with pytest.raises(errors.CheckViolation):
        _reserve(env, tenant, "STEPS", 1, "has space and 'quotes'")
