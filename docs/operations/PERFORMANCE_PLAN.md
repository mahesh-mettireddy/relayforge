# Performance measurement plan (TASK-48 preparation)

Status: **plan and tools only. Nothing has been measured and no figure appears in this document.** TASK-48 depends on TASK-39 (`docs/TASKS.md`), which has not run, and the `api`, `relay` and `worker` processes are placeholders. A measurement needs a running application.

No capacity, throughput, latency, availability or recovery-time claim may be made from this plan, from the stub tests, or from any result labelled `simulated`.

## Tools

`scripts/ops/bench/run.py` (code in `scripts/ops/bench/`, tests in `tests/operations/test_bench.py`). Standard library only.

| Scenario | What it does | Needs |
|---|---|---|
| `api-admission` | Bounded burst of POST requests to `--path`. Counts statuses and 429 or 503 rejections. | A running API |
| `reads` | Bounded GET load. Status counts and latency percentiles. | A running API |
| `sse` | Opens N streams for a duration. Counts `data:` lines and time to first event. | A running API |
| `queue-pressure` | A burst larger than the concurrency. Counts refusals. Does not read queue depth. | A running API |
| `context-assembly` | POST timing for a context assembly endpoint given by `--path`. No such endpoint exists yet. | Endpoint not yet implemented |
| `pg-stats` | One read-only query on `pg_stat_database` and `pg_stat_activity`. | `psql`, a read role |
| `temporal-throughput` | Workflow count twice with the `temporal` CLI, difference over an interval. | `temporal` CLI |
| `cpu-mem` | CPU percent of one core and resident memory for local PIDs from `/proc`. Linux only. | Local processes |

Safety rules built into the tool:

- Targets must be loopback (`localhost`, `127.0.0.0/8`, `::1`). A DNS name is never treated as local. Anything else is refused with exit code 2 and nothing is sent, unless `--allow-non-local-target` is given. Use that flag only for a system you own and may load.
- Hard caps: concurrency 64, duration 300 s, 100,000 requests per run.
- `--target-kind` is required. `stub` results are labelled `simulated`. `deployment` results are labelled `measured`. Every result carries the host, platform, time and a note that it describes that target only.
- No credentials in URLs. The database password only travels through a `PGPASSFILE`.

Example against a local stub or a local stack:

```
python scripts/ops/bench/run.py reads --target http://127.0.0.1:8080 --target-kind deployment --path /healthz --requests 200 --concurrency 8 --output /path/outside/repo/reads.json
```

## Plan

1. Preconditions: TASK-39 complete, the application processes implemented, a stack started from a clean clone ([INSTALL](../runbooks/INSTALL.md)), synthetic data only, the host's Docker memory allocation recorded.
2. Idle baseline: `cpu-mem` and `docker stats --no-stream` with no load. Record.
3. One scenario at a time, concurrency stepped from 1 upward within the caps, each run repeated at least three times. Keep the raw JSON outside the repository until reviewed, then store it under `docs/evidence/operational-readiness/` with the commit, host and date.
4. Pair load scenarios with `pg-stats` (connections against `max_connections`) and `cpu-mem` on the same host, to see which limit is reached first.
5. Compare the observed peaks with the provisional `mem_limit` values in `deploy/compose/compose.yml`. A limit changes only from a recorded measurement plus a headroom approved by the architecture lead (DEPLOYMENT 4.3).
6. For a candidate host ([DEPLOYMENT_OPTIONS.md](DEPLOYMENT_OPTIONS.md)) repeat on that host. A different host needs its own measurement.

## What the results can and cannot say

- A `measured` result is a statement about one deployment, one host and one time. It is not a guarantee.
- Averages across hosts or runs are not combined. Percentiles come from the run's own samples and are reported with the sample count.
- Queue backlog, workflow task latency and outbox lag are not measured by the HTTP scenarios. They need `pg-stats` queries on outbox tables and Temporal metrics that this tool does not read.
- Unknown stays unknown: if a tool is missing the scenario reports `SKIPPED_NO_TOOL`.

Related: [CAPACITY_LIMITS runbook](../runbooks/CAPACITY_LIMITS.md).
