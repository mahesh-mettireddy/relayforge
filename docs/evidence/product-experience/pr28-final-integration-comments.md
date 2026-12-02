# Drafted PR #28 comments after integration (FEAT-004)

Status: drafted, not posted. Integration SHA: **b690bdd** (`origin/chore/ci-strategy`). Post with `gh api repos/mahesh-mettireddy/relayforge/issues/28/comments -f body="$(cat <section>)"`. Earlier gap comments are in `pr28-contract-gap-comments.md` and still apply.

## Comment A: run endpoints verified at the HTTP layer, no browser run possible

At b690bdd the real API serves api_040, api_041, api_042, api_043, api_044, api_045, api_049, api_001, api_002 and api_004. I recorded real responses (PostgreSQL 16.2, Alembic 0001 to 0003, uvicorn, no Temporal) and replay them in `frontend/src/testing/realBackend/realBackendContract.test.ts`. The frontend accepts admission and replay (`Idempotent-Replayed`), commands in `PERSISTED/PENDING`, SSE framing with `retry:` and `: keepalive`, duplicate and reordered frames, and 409 `STREAM_CURSOR_AHEAD`.

Blocked: Playwright `stack` and `stack-auth` need an OIDC provider. `backend/src/relayforge/api/auth/router.py:108` (`/auth/callback`) is the only way to create a cookie session. Request: a CI-only or compose-only login path (Dex in `ci-browser`, or a test-only session mint behind a flag that cannot be enabled in production) so the browser projects can run. Until then no menu is INTEGRATION_VERIFIED.

## Comment B: `GET /health/ready` 503 body

`backend/src/relayforge/api/health.py:24-25` raises `SERVICE_UNAVAILABLE` (ErrorEnvelope). `contracts/openapi.json` api_002 should document the 503 as ErrorEnvelope. The console now reads any 503 from readiness as "Not ready".

## Comment C: operations the console calls that the integration SHA does not serve

Each view shows UNAVAILABLE with the operation name and does not display substitute data.

- Run detail: api_046 `GET /v1/runs/{id}/actions`, api_047 `GET /v1/runs/{id}/context`, api_048 `GET /v1/runs/{id}/artifacts`. Mission Control draws only the Plan and Context nodes and the Context Inspector shows nothing without them.
- Approvals: api_050, api_051, api_052, api_053. Reconcile: api_055.
- Studio dependencies: api_020 to api_026 (contracts), api_030 to api_037 (profiles, prompts, policies). Without them no published `contract_revision` can be chosen to start a run through the UI.
- Registry and governance: api_010 to api_016, api_070 to api_072, api_110 to api_114.
- Evaluation, audit, operations, settings: api_060 to api_064, api_080 to api_082, api_090 to api_093, api_115, api_116, api_003.
- Identity: api_005 `GET /v1/workspaces`, and a cookie-session workspace switch (see comment 1 of `pr28-contract-gap-comments.md`).

## Comment D: contract and behavior notes from the recorded run responses

- `POST /v1/runs` has no preflight or dry validation operation. The console gates the Start button from published revision, mode and `run:create` and relies on the 422 `field_errors` after submission (`admit_run_invalid` capture: `mode`, `LITERAL_ERROR`).
- After `POST /v1/runs/{id}/cancel` with no worker, `Run.status` stays `QUEUED`. The pending intent is visible only through `pending_command_count`, `pause_requested` and the command list. If a `CANCEL_REQUESTED` projection is intended before the worker applies it, the run row should expose it. The console never reports a cancel as applied before a `command.applied` event or an `APPLIED` command.
- Run events carry a free-form `data` object (`RunEvent.data`). The console renders only the event type and sequence.
- `Activation`, `Capability` and `Me` remain bare or narrower than the backend payloads. The console parses them defensively and shows UNKNOWN for missing fields.
