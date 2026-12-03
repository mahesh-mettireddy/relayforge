# Incident response (DEP-RB-05)

Part of the [runbook index](README.md). Written from `docs/DEPLOYMENT.md` and read-only checks of `deploy/`. Placeholders in angle brackets are filled from the deployment, never from this document.

## Preconditions

- Operator access to the host and, where available, the Operations view. A place to record the timeline that is not the repository.

## Commands

```
docker compose -f deploy/compose/compose.yml ps
docker stats --no-stream
docker compose -f deploy/compose/compose.yml logs --tail 200 <service>
docker compose -f deploy/compose/compose.yml stop caddy
```
Contain first when there is any sign of unauthorized access, data leak or runaway writes: stop admission (`caddy`), revoke affected activations and capabilities with the audited admin commands, stop the relevant worker. Safety before service.

## Expected

- No new work accepted while contained. Container states and restart counts known.

## Verification

- Classify by symptom (DEP-RB-05 step 3). After recovery run one reconciliation sweep and check the unresolved-effects count returns to a known value ([RECONCILIATION.md](RECONCILIATION.md)).

## Recovery

- Never force an unknown outcome to success. Do not paste secrets, prompts or raw data into incident notes, use IDs. If a secret may have leaked, [SECRET_ROTATION.md](SECRET_ROTATION.md).

## Known limitations

- Alert thresholds are not set. The admin revoke commands and the Operations view are not implemented yet.
- Not exercised, no incident drill has been run.

## Exercised

NO. Not run against a live stack. Commands and file references were checked statically by `scripts/ops/check_runbooks.py` (paths exist, compose services and profiles exist in `deploy/compose/compose.yml`). No Docker was available.
