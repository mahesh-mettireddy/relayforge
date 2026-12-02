# SPK-02 result: Temporal Python SDK

Status: PASSED LOCALLY on one configuration. NOT YET CONFIRMED IN CI. Do not mark TASK-07 done until the `spk-02-temporal` workflow is green.

## What ran locally (Python 3.11.15, Linux)

`temporalio==1.9.0`, `pytest==8.4.1`, `pytest-asyncio==0.26.0`. The SDK test environment (`WorkflowEnvironment.start_local()`) downloaded and ran the Temporal CLI 1.10.1 dev server (server 1.32.2, in-memory persistence). 6 passed in about 12 s:

| Test | Shows |
|---|---|
| `test_approval_signal_happy_path` | Workflow, two activities, approval signal, query; nothing is dispatched before approval; one receipt after. |
| `test_rejection_does_not_dispatch` | Rejection signal ends the run with no dispatch. |
| `test_worker_kill_and_resume_same_run` | Worker in a subprocess killed with SIGKILL while awaiting approval; the signal is accepted with no worker alive; a new worker process resumes the same run ID and completes; exactly one receipt. |
| `test_replay_passes_and_nondeterminism_fails` | `Replayer` passes on a recorded history; a same-name workflow with a different command sequence raises `temporalio.workflow.NondeterminismError`. |
| `test_start_policy_names_d_a18` | Names below. Duplicate start while running returns the same run ID; start after close raises `WorkflowAlreadyStartedError`; `recon:<tenant>:<action_id>:<n>` ID starts independently. |
| `test_schedule_skip_overlap_runs_sweep` | A Schedule with `ScheduleOverlapPolicy.SKIP` can be created, triggered, fires the workflow, and is deleted. |

## Exact SDK names (D-A18)

- `temporalio.common.WorkflowIDReusePolicy.REJECT_DUPLICATE`
- `temporalio.common.WorkflowIDConflictPolicy.USE_EXISTING`
- `temporalio.exceptions.WorkflowAlreadyStartedError` (treat as delivered)
- Passed as `id_reuse_policy=` and `id_conflict_policy=` to `Client.start_workflow`.
- Schedules: `temporalio.client.Schedule`, `ScheduleActionStartWorkflow`, `SchedulePolicy(overlap=ScheduleOverlapPolicy.SKIP)`.
- Replay: `temporalio.worker.Replayer(workflows=[...]).replay_workflow(history)`; failure type `NondeterminismError`.

## Choices

- Async test plugin: `pytest-asyncio` (module loop scope, because the dev server fixture is module scoped).
- Local classes cannot be workflow definitions in the SDK, so the changed workflow for the replay failure test is module level.

## Not verified (open)

- CI run on Python 3.11 and 3.12 (workflow `.github/workflows/spk-02-temporal.yml`). 3.12 never ran locally. The dev server download needs network access to Temporal's release host in CI.
- Compatibility with the `temporalio/server` and `temporalio/admin-tools` images on PostgreSQL 16 (TRD pinning row). This spike uses the CLI dev server with in-memory persistence, so it does not validate the PostgreSQL schema job, the pinned image combination, or Compose.
- Workflow-task latency under Presidio CPU load (ADR "GIL" consequence). Not measured.
- Behaviour of the Schedule over time (only a manual trigger was exercised), and worker kill during an activity in flight (only kill while awaiting a signal).
- Server and SDK version pins for production are not decided here; 1.9.0 is the version that was tested.
