# Worker restart and workflow recovery (DEPLOYMENT section 5, NFR-38, INV-12, INV-13)

Part of the [runbook index](README.md). Written from `docs/DEPLOYMENT.md` and read-only checks of `deploy/`. Placeholders in angle brackets are filled from the deployment, never from this document.

## Preconditions

- Know whether runs are in flight. `stop_grace_period` is 30 s for every service in the compose file.
- Temporal reachable. The outbox and event sequence are intact.

## Commands

```
docker compose -f deploy/compose/compose.yml stop worker
docker compose -f deploy/compose/compose.yml up -d worker
docker compose -f deploy/compose/compose.yml logs --tail 100 worker
```
Temporal re-delivers unfinished activities. After a crash, list intents in `INTENT_RECORDED`, `DISPATCHING` or `OUTCOME_UNKNOWN` with `python scripts/ops/restore.py --print-checks` (read-only queries, run as a role that bypasses RLS) and follow [RECONCILIATION.md](RECONCILIATION.md).

## Expected

- The worker reconnects to Temporal and the database and becomes ready. In-flight workflows continue or wait for reconciliation.

## Verification

- Open workflows have a worker polling their task queue. No action intent stays in `DISPATCHING` beyond the reconciliation sweep.
- An unknown outcome is never marked success without evidence (INV-12) and a non-idempotent unknown write is never retried automatically (INV-13).

## Recovery

- If the worker crash-loops, stop it, keep admission closed, and use [INCIDENT_RESPONSE.md](INCIDENT_RESPONSE.md). Do not delete workflow history to clear a stuck run.

## Known limitations

- The `api`, `relay` and `worker` entry points (`backend/src/relayforge/entrypoints/api.py`, `relay.py`, `worker.py`) contain only a docstring at the time of writing, so the `app` profile cannot start a working application yet. Steps that need them are written from DEPLOYMENT.md and cannot be run.
- Workflow definitions are not implemented (`backend/src/relayforge/worker/workflows/__init__.py` is empty), so this procedure cannot be run.

## Exercised

NO. Not run against a live stack. Commands and file references were checked statically by `scripts/ops/check_runbooks.py` (paths exist, compose services and profiles exist in `deploy/compose/compose.yml`). No Docker was available.
