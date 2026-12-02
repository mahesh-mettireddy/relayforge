# Capacity limits and resource pressure (DEPLOYMENT 4.3, NFR, TASK-48)

Part of the [runbook index](README.md). Written from `docs/DEPLOYMENT.md` and read-only checks of `deploy/`. Placeholders in angle brackets are filled from the deployment, never from this document.

## Preconditions

- Docker memory allocation known from `docker info`. Limits in `deploy/compose/compose.yml` are provisional until TASK-13 measures them.

## Commands

```
docker info
docker stats --no-stream
docker inspect --format '{{.Name}} OOMKilled={{.State.OOMKilled}} Restarts={{.RestartCount}}' $(docker ps -q)
python scripts/ops/bench/run.py --help
```
The bench tool is a preparation tool: see [PERFORMANCE_PLAN.md](../operations/PERFORMANCE_PLAN.md). It targets only local addresses unless told otherwise and labels each result as measured or simulated.

## Expected

- A table of observed peak memory and CPU per service from a recorded run, with the date, commit and host.

## Verification

- A limit is changed only from a recorded measurement plus a stated headroom approved by the architecture lead. The sum of limits stays below the Docker allocation minus a reserve (D-A06).

## Recovery

- On OOM kills: stop the load, keep the evidence (`docker inspect` output), raise the limit only after a measurement. Reduce connection pool sizes together with the database connection limit.

## Known limitations

- No capacity number is stated or claimed in this repository. The sums in [DEPLOYMENT_OPTIONS.md](../operations/DEPLOYMENT_OPTIONS.md) are arithmetic over provisional limits.
- TASK-48 depends on TASK-39 and has not run.

## Exercised

NO. Not run against a live stack. Commands and file references were checked statically by `scripts/ops/check_runbooks.py` (paths exist, compose services and profiles exist in `deploy/compose/compose.yml`). No Docker was available.
