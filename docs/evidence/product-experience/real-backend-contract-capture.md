# Real-backend contract capture (FEAT-004)

Integration SHA: **b690bdd** (merged into `feat/product-experience` at 0137e17). Date: 2026-12-02.

## What was run

The real API (`create_app`, uvicorn on loopback) over PostgreSQL 16.2 with the production Alembic revisions 0001 to 0003,
started natively as described in `live-backend-attempt.md`. Authentication is a bearer token signed with the test JWKS
(the integration suite fixture). The script `capture_run_contract_test.py.txt` (rename to `test_zz_capture.py`, place it in
`tests/integration/api/`, set `CAPTURE_OUT` and `RELAYFORGE_TEST_ADMIN_DSN`) admits a run, replays the admission, sends an
invalid admission, reads the run and list, sends PAUSE, an invalid ADJUST_BUDGET and a stale-revision command, cancels,
commits two worker events as rf_admin, reads the SSE stream from `Last-Event-ID: 0` for two seconds, and requests a cursor
ahead of the head. Output: `frontend/src/testing/realBackend/captures.json` (synthetic tenant, no tokens or cookies).

## What it proves, and what it does not

Proves: the frontend parsers and state machines accept the real wire format for api_040, 041, 042, 043, 044, 045, 049
(`frontend/src/testing/realBackend/realBackendContract.test.ts`, 13 tests): admission and replay headers, error envelopes
and field codes, command PERSISTED state shown as pending, SSE framing with `retry:` and keepalive lines, in-order apply,
duplicate drop and reorder with the recorded frames.

Does not prove: any browser behavior, cookie sessions, CSRF, workspace switching, rendering, accessibility or performance
against a real backend. No menu is INTEGRATION_VERIFIED because of this capture.

## Why no browser run

- `RF_OIDC_*` need an identity provider (Dex in Compose). None is available and podman and docker fail (`conmon`).
- The backend has no development login. Cookie sessions are only created by `GET /auth/callback` after a real code exchange.
- Playwright `stack` and `stack-auth` therefore have no `E2E_BASE_URL` to run against. Both are BLOCKED, not skipped.
- Temporal is not available, so runs stay QUEUED and no worker events exist except those the capture script commits as rf_admin.
- Axe on populated, error and dialog states with real data, populated screenshots with real demo data, and runtime
  performance traces against a real backend are BLOCKED for the same reason. Fixture-based axe and screenshots from FEAT-003 remain.

## Findings from the capture

1. `GET /health/ready` 503 is an ErrorEnvelope. Fixed in `src/pages/operations/index.tsx`, test added.
2. Run admission returns `run_id`, matching Studio. No change needed.
3. After `cancel`, the run keeps its status and shows `pause_requested: true` and `pending_command_count: 2`. Cancel intent is visible only in the commands list and the counter. A `CANCEL_REQUESTED` status appears only once a worker applies it. The console does not claim cancellation.
4. `command.accepted` is the only event that announces commands before a worker acts, and `REFRESH_EVENTS` includes it.
