# Observability degradation (DEP-22, DEPLOYMENT section 5)

Part of the [runbook index](README.md). Written from `docs/DEPLOYMENT.md` and read-only checks of `deploy/`. Placeholders in angle brackets are filled from the deployment, never from this document.

## Preconditions

- Know that telemetry is not business truth. A collector outage must not stop business work.

## Commands

```
docker compose -f deploy/compose/compose.yml ps
docker compose -f deploy/compose/compose.yml logs --tail 100 <service>
docker stats --no-stream
```
The compose file has no `otel-collector` service and the `obs` network has no members. Where a collector is added later, stop it with `docker compose -f deploy/compose/compose.yml stop <collector service>` to simulate loss.

## Expected

- With telemetry down, API, worker and the Run Store keep working. Gaps are visible as missing data only.

## Verification

- `GET /health/ready` of each service is unaffected by the collector. The Operations view shows the gap (not implemented yet).

## Recovery

- Restore the collector and accept the gap. Do not backfill telemetry into the audit log. Audit write failures are different: writes are blocked by design, fix the database path.

## Known limitations

- No collector, no metrics endpoint and no Operations view exist yet. Alert thresholds are to be set after measurement (DEP-22).
- Not exercised.

## Exercised

NO. Not run against a live stack. Commands and file references were checked statically by `scripts/ops/check_runbooks.py` (paths exist, compose services and profiles exist in `deploy/compose/compose.yml`). No Docker was available.
