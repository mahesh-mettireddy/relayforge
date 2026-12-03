# Temporal worker upgrade and version drain (DEP-RB-04, DEP-14)

Part of the [runbook index](README.md). Written from `docs/DEPLOYMENT.md` and read-only checks of `deploy/`. Placeholders in angle brackets are filled from the deployment, never from this document.

## Preconditions

- Replay tests against stored histories pass, including long waits and Continue-As-New. A failure blocks the release.
- The routing mechanism (new task queue name per version, or SDK worker versioning) chosen by SPK-02, recorded as an ADR if needed.

## Commands

```
docker compose -f deploy/compose/compose.yml stop worker
docker compose -f deploy/compose/compose.yml up -d --build worker
docker compose -f deploy/compose/compose.yml ps worker
```
Compatible change: rolling restart as above. Incompatible change: start workers for the new routing target, route new starts there, keep old workers until the count of open old-version workflows is zero, then stop them. The exact Temporal visibility query comes from SPK-02 and is not invented here.

## Expected

- No open workflow is left without a worker for its version.

## Verification

- The count of open old-version workflows is visible and reaches zero before old workers stop. Record version, replay evidence and drain time in the release record.

## Recovery

- If replay fails, do not roll out. Keep the old workers and the old routing target. Never terminate old workers while open workflows depend on them. Pause admission if the drain window is too long.

## Known limitations

- The `api`, `relay` and `worker` entry points (`backend/src/relayforge/entrypoints/api.py`, `relay.py`, `worker.py`) contain only a docstring at the time of writing, so the `app` profile cannot start a working application yet. Steps that need them are written from DEPLOYMENT.md and cannot be run.
- No workflow histories exist to replay yet. The versioning mechanism is undecided.

## Exercised

NO. Not run against a live stack. Commands and file references were checked statically by `scripts/ops/check_runbooks.py` (paths exist, compose services and profiles exist in `deploy/compose/compose.yml`). No Docker was available.
