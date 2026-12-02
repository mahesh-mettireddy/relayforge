# SPK-08 result: stack footprint on a hosted runner

Status: **NOT MEASURED.** No number in this file is valid until copied from a `footprint-evidence` artifact (`footprint.json`) of a `ci-integration` run, with the run URL recorded below. Do not mark TASK-13 VERIFIED, and do not derive final memory limits, until then.

## Source of the numbers

| Item | Value |
|---|---|
| Workflow, job | `ci-integration`, `footprint` |
| Run URL | TBD |
| Commit SHA | TBD |
| Artifact | `footprint-evidence` / `footprint.json` |
| Date | TBD |

## Method (fixed by `scripts/ci/measure_footprint.py`)

- Stack: `deploy/compose/compose.yml` plus `examples/compose.demo.yml`, profiles `demo` and `app`.
- Order: `docker compose build`, then `up -d --wait`. Startup time is the `up --wait` duration (build excluded, reported separately).
- Settle 30 s after healthy, then `docker stats --no-stream` on every running container each 10 s for 120 s.
- Load: none. Idle only. No real endpoint exists to drive without inventing traffic. A loaded measurement needs a follow-up once the API serves real routes.
- Refusal rule: the script records no figures unless every compose service is running (exited 0 one-shot services excepted), healthy where a healthcheck exists, and has a restart count of zero, checked before and after sampling. Otherwise `footprint.json` has `status: refused` with the reasons and container states only. A valid run is labelled synthetic (idle, no real traffic) and records the candidate SHA, host and Docker versions, limits and sample counts.
- Known blocker on PR #18: the `api` and `worker` services restart in CI, so the run is refused until the compose stack fix (branch `feat/task-16d-temporal-ns`) is merged. No run has produced valid numbers.
- Failure rules: any restart, any OOM kill, any container not running (exited 0 one-shot services excepted), or peak memory above the configured `mem_limit`.

## Host (from the artifact)

| Field | Value |
|---|---|
| nproc | TBD |
| Memory (MiB) | TBD |
| Docker server | TBD |
| Compose | TBD |
| Runner image | TBD |

## Per-service results (from the artifact)

| Service | Image MiB | Mem mean MiB | Mem peak MiB | Provisional limit MiB | CPU mean % | CPU peak % | Restarts | OOM | Status |
|---|---:|---:|---:|---:|---:|---:|---:|---|---|
| TBD | | | | | | | | | |

Totals: build TBD s, start to healthy TBD s, sum of peaks TBD MiB, sum of limits TBD MiB.

## Findings

TBD after the run. Record: limits that were exceeded or too loose, whether limits were enforced on this Docker version (DEPLOYMENT.md section on resource limits), whether `depends_on` health and completion conditions worked on this Compose version, and what does not fit.

## Exit criteria

- [ ] Run is green and linked above.
- [ ] Every figure above is copied from `footprint.json`.
- [ ] Proposed limits (observed peak plus headroom approved by the architecture lead) recorded in DEPLOYMENT.md, replacing the provisional values in `compose.yml`.
- [ ] Load measurement status stated (not done, or done with the method).
