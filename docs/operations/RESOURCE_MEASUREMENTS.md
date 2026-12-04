# Resource measurements: demo capacity (Phase C and D)

Every number in the "Before" tables comes from a CI artifact of a run named in the table caption. Nothing here was estimated or measured on a developer machine. The "After" column is empty until the same jobs have run on the branch that carries the capacity profile. An empty cell reads **not measured**, never zero.

All figures are synthetic: a hosted runner, one deterministic Shadow run, no real traffic, no model call. They are not a production sizing. Memory is the container working set reported by `docker stats --no-stream`, sampled every 3 to 10 seconds (see `scripts/ci/measure_footprint.py`), so a short spike between two samples is not seen.

## Sources

| Id | Artifact | CI run | Commit | Load |
|---|---|---|---|---|
| A | `demo-up-evidence/demo-footprint.json` | [ci-integration 47345552151](https://github.com/mahesh-mettireddy/relayforge/actions/runs/47345552151) | efbd1ef | `scripts/demo/up.sh` finished, its Shadow run completed, then 60 s window, 15 s settle, none |
| B | `native-arm64-l1-evidence/idle-footprint.json` | [ci-oci-arm64 47345552388](https://github.com/mahesh-mettireddy/relayforge/actions/runs/47345552388) | efbd1ef | idle, 15 s window |
| C | `native-arm64-l1-evidence/active-footprint.json` | same run as B | efbd1ef | authenticated Shadow browser journey, 30 s window |
| D | `native-arm64-l1-evidence/active-footprint.json` | [ci-oci-arm64 47344421100](https://github.com/mahesh-mettireddy/relayforge/actions/runs/47344421100) | d7a9c8e | as C, an earlier commit |
| E | `footprint-evidence/footprint.json` | ci-integration 47345552151 | efbd1ef | idle, 120 s window, 30 s settle, built and started inside the job |

Runner: 4 vCPU, about 15 GiB memory, Docker 28.0.4. The artifacts do not record the CPU architecture of sources A and E. B, C and D come from the native ARM64 workflow. Do not compare image sizes between A and B as like for like.

## Before: memory and image size per service (MiB)

`Limit` is the Compose `mem_limit`. Sum of peaks is the sum over containers of each one's peak sample.

| Service | Image | A idle mean | A idle peak | B idle peak | C active peak | C active CPU peak % | Limit |
|---|---:|---:|---:|---:|---:|---:|---:|
| api | 192 | 60.8 | 61.0 | 63.1 | 65.8 | 3.2 | 256 |
| caddy | 121 | 10.7 | 11.4 | 11.2 | 13.5 | 0.45 | 128 |
| dex | 110 | 8.4 | 8.7 | 9.0 | 8.1 | 4.46 | 128 |
| egress-proxy | 218 | 21.3 | 21.7 | 21.6 | 21.3 | 0.02 | 128 |
| example-mcp | 148 | 39.7 | 39.7 | 39.8 | 39.6 | 0.15 | 128 |
| example-postgres | 412 | 26.9 | 27.2 | 26.7 | 27.2 | 4.32 | 256 |
| example-tickets | 118 | 20.8 | 29.0 | 20.6 | 20.1 | 0.01 | 128 |
| frontend | 77 | 3.9 | 4.1 | 3.7 | 3.7 | 0.02 | 64 |
| gateway | 240 | 17.1 | 17.5 | 17.9 | 17.9 | 10.57 | 256 |
| postgres | 412 | 121.3 | 122.1 | 119.9 | 134.1 | 5.19 | 512 |
| relay | 192 | 60.3 | 60.4 | 60.4 | 60.4 | 0.08 | 256 |
| temporal | 317 | 76.1 | 76.6 | 79.8 | 81.3 | 4.13 | 768 |
| worker | 507 | 156.8 | 157.5 | 162.3 | 162.6 | 0.02 | 768 |
| **Sum of peaks** | | | 637.0 | 635.8 | 655.7 | | 3776 |

One-shot services (`migrate`, `temporal-schema`, `temporal-namespace`) exited 0 and are not sampled. Source D (commit d7a9c8e) shows a sum of peaks of 698.0 MiB under the same browser journey as C (655.7 MiB), so two runs of different commits differ by 42 MiB in the active figure on this runner. A before and after difference smaller than that is not a finding.

## Before: the eight measures asked for

| Measure | Before | Source | After |
|---|---|---|---|
| Idle memory | Sum of peaks 635.8 to 637.0 MiB across 13 long-running containers. Largest: worker 157 to 162, postgres 120 to 122, temporal 76 to 80, api 61 to 63, relay 60 | A, B | not measured |
| Peak memory during execution | Sum of peaks 655.7 MiB (C) and 698.0 MiB (D) during an authenticated Shadow journey. postgres 134.1 MiB in C against 119.9 idle in B. The 30 s window and 3 s interval may miss a shorter spike | C, D | not measured |
| CPU utilization | Peak per service during the journey (C): gateway 10.57 %, postgres 5.19 %, dex 4.46 %, example-postgres 4.32 %, temporal 4.13 %, api 3.2 %. Mean and peak per container are in the JSON | C | not measured |
| Startup duration | `docker compose up -d --wait` to healthy: 42.5 s (E), 43.5 s in A (images already built). Image build 119.6 s (E) | A, E | not measured |
| Workflow latency | Not measured before. `scripts/demo/wait_shadow_run.py --result` and `measure_footprint.py` now record the server-stamped admission to terminal time of the demo Shadow run (`shadow_run` in the footprint JSON) | none | not measured |
| Database connections | Not measured before. `measure_footprint.py` now records connections per role from `pg_stat_activity` (`database_connections` in the footprint JSON) | none | not measured |
| Container image sizes | Unique images total 3276 MiB (A) and 3366 MiB (B). Largest: temporal-schema and namespace image 817 to 846 MiB, worker 507 MiB (A) | A, B | not measured, this change does not alter any image |
| Concurrent admission and execution | Not measured in CI before. `tests/performance/test_demo_admission.py` (see below) asserts the behavior. CI has not yet produced its report | none | not measured |
| Resource recovery after workflow completion | A is sampled after the Shadow run completed: sum of peaks 637.0 MiB against 635.8 MiB idle in B. No sample exists between run start and run end in the same job | A, B | not measured |

## What this change alters

| Setting | Production default (unchanged) | Demo profile (`deploy/demo/.env.example`) | Effect on the measures |
|---|---|---|---|
| `RF_API_POOL_MIN` / `RF_API_POOL_MAX` | 1 / 10 | 1 / 4 | At most 4 pooled PostgreSQL connections from the API instead of 10. Expected effect is on `database_connections` and on postgres backend memory. API resident memory is unlikely to move |
| `RF_API_POOL_TIMEOUT_SECONDS` | 5 | 5 | An exhausted pool answers 503 after 5 s, not an unbounded wait |
| `RF_SSE_MAX_STREAMS_PER_PRINCIPAL` / `_PER_TENANT` | 5 / 50 | 2 / 10 | Bounded event streams for five users |
| `max_concurrent_runs` (workspace setting) | set by the workspace | 1, passed to provisioning as `RELAYFORGE_DEMO_MAX_CONCURRENT_RUNS` | A second admission in the same workspace is refused with 429 `QUOTA_EXCEEDED` and `Retry-After`. `demo_limits()` in `infrastructure/provisioning/workspace_steps.py` reads the variable (1 to 50, default 5 when unset). The admission test sets the limit directly in the database |

Worker concurrency (`max_concurrent_activities`, `max_concurrent_workflow_tasks`) is configurable through `RELAYFORGE_WORKER_MAX_CONCURRENT_ACTIVITIES` and `RELAYFORGE_WORKER_MAX_CONCURRENT_WORKFLOW_TASKS` (`concurrency_options` in `backend/src/relayforge/entrypoints/worker.py`). An unset or empty variable keeps the Temporal SDK default, which is what production does. The demo profile sets both to 2 (`DEMO_WORKER_MAX_CONCURRENT_ACTIVITIES`, `DEMO_WORKER_MAX_CONCURRENT_WORKFLOW_TASKS` in `deploy/demo/.env.example`, exported by `scripts/demo/lib.sh`). The "Before" figures above were measured before this setting existed. Model request budgets and execution deadlines are contract budgets and workspace ceilings (`run_budget_ceilings`), and evidence retention is a workspace setting. They are already configurable and are not changed here.

## Concurrent admission check

`pytest tests/performance/test_demo_admission.py --concurrency 5` starts the real API process with PostgreSQL row-level security and asserts:

1. Five users, each in their own workspace with `max_concurrent_runs = 1`, admit a Shadow run at the same moment and all five get 202.
2. Each user lists only their own runs and gets 404 for another workspace's run id.
3. Six simultaneous admissions into one workspace with a limit of 1 give exactly one 202 and five 429 `QUOTA_EXCEEDED`, each with a positive `Retry-After`. Active runs in that workspace stay at 1.
4. The API process holds no more PostgreSQL connections than `RF_API_POOL_MAX` plus the connections it keeps outside the pool, which the test counts before any load.

The test passed in a local disposable PostgreSQL. The figures that run produced are not reported here because they did not come from CI. The test writes a `demo_admission` entry to the T24 performance report, which the CI performance job uploads.

## After

To fill the "After" column, run the same jobs on the branch that carries this change and add a table here with the run ids: `ci-integration` (`demo-up-evidence`, `footprint-evidence`, which now include database connections and Shadow run latency) and `ci-oci-arm64` (`native-arm64-l1-evidence`). Report the spread of repeated runs next to any claimed improvement.
