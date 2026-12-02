"""TASK-39 (worker kill): a real worker process is killed with SIGKILL at each boundary of a dispatch. Whatever
the point, the target holds at most one ticket, the recovery path never sends again, and the action ends in a
state that matches the target (INV-12, INV-13)."""
import asyncio
import json
import os
import signal
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import psycopg
import pytest
from dsp_support import TicketAdapter, action_status, count, executor, make_scenario, reservation

from relayforge.application.dispatch import DispatchStatus

pytestmark = [pytest.mark.requires_db, pytest.mark.asyncio(loop_scope="session")]
HERE = Path(__file__).resolve().parent


def run_killed(db: SimpleNamespace, sc, tickets: SimpleNamespace, kill_at: str) -> int:  # type: ignore[no-untyped-def]
    job = {"base": tickets.base, "read": tickets.read, "write": tickets.write, "timeout": 0.5, "margin": 0.5,
           "tenant": str(sc.t.tenant), "run": str(sc.run), "action": str(sc.action),
           "hash": sc.expected.action_hash.hex(), "dep": sc.expected.dependency_vector_hash.hex(),
           "approval": str(sc.approval)}
    env = {**os.environ, "RF_CHAOS": json.dumps(job), "RF_CHAOS_DSN": db.dsn["rf_worker"], "RF_CHAOS_KILL_AT": kill_at,
           "PYTHONPATH": os.pathsep.join([str(HERE), str(HERE.parents[1] / "fixtures"), str(HERE.parents[1] / "security"),
                                  os.environ.get("PYTHONPATH", "")])}
    proc = subprocess.run([sys.executable, str(HERE / "dsp_killworker.py")], env=env, timeout=60,  # noqa: S603 - fixed argv
                          capture_output=True, check=False)
    return proc.returncode


def tickets_of(adapter: TicketAdapter, sc) -> int:  # type: ignore[no-untyped-def]
    return len(adapter.tickets_for(sc.args["reference"]))


async def test_worker_killed_without_cleanup_at_each_boundary_never_duplicates_the_write(
    db: SimpleNamespace, admin: "psycopg.Connection", tenant: SimpleNamespace, tickets: SimpleNamespace
) -> None:
    adapter = TicketAdapter(tickets.base, tickets.read, tickets.write)
    expectations = {
        # kill point: (status after the kill, tickets at the target, final status after recovery)
        "after_intent": ("INTENT_RECORDED", 0, "VERIFIED_SUCCESS"),
        "after_policy": ("INTENT_RECORDED", 0, "VERIFIED_SUCCESS"),
        "after_claim": ("DISPATCHING", 0, "VERIFIED_NO_EFFECT"),
        "before_send": ("DISPATCHING", 0, "VERIFIED_NO_EFFECT"),
        "after_send": ("DISPATCHING", 1, "VERIFIED_SUCCESS"),
    }
    for point, (after_kill, at_target, final) in expectations.items():
        sc = make_scenario(admin, tenant)
        assert run_killed(db, sc, tickets, point) == -signal.SIGKILL, point
        assert action_status(admin, sc) == after_kill, point
        assert tickets_of(adapter, sc) == at_target, point

        ex = executor(db, adapter, worker="recovery", timeout=0.5, margin=0.5, verifier=adapter, reconciler=adapter)
        if after_kill == "DISPATCHING":
            assert (await ex.dispatch(sc.ref, sc.expected)).status is DispatchStatus.IN_FLIGHT, point  # claim still live
            await asyncio.sleep(1.2)
            again = await ex.dispatch(sc.ref, sc.expected)
            assert (again.status, again.reason_code) == (DispatchStatus.NEEDS_RECONCILIATION, "CLAIM_WITHOUT_RECEIPT")
            assert tickets_of(adapter, sc) == at_target, point  # recovery sent nothing
            await ex.reconcile(sc.ref)
        else:
            await ex.dispatch(sc.ref, sc.expected)
        assert action_status(admin, sc) == final, point
        assert tickets_of(adapter, sc) == 1 - (final == "VERIFIED_NO_EFFECT"), point
        # this process sent only where the kill came before any claim; a recovery path never sends
        assert adapter.sent.count(sc.key) == (1 if after_kill == "INTENT_RECORDED" else 0), point
        assert count(admin, "action_intents", sc) == 1 and count(admin, "action_attempts", sc) == 1
        r = reservation(admin, sc)
        assert r is not None and r[0] == "RELEASED", point
