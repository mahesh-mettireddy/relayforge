# RelayForge frontend

React, TypeScript, Vite, Tailwind (ADR-01). Spec: `docs/UI_UX_SPEC.md`.

```text
npm ci --ignore-scripts
npm run lint && npm run typecheck && npm test -- --run
npm run build        # also fails if test fixtures leaked into dist
npx playwright test  # builds, serves the preview, runs shell e2e and axe checks
```

## Typed API client

`src/api/generated/schema.ts` is generated, never edited by hand:

```text
OPENAPI_SPEC=path/to/openapi.json npm run gen:api
```

Default spec is `../contracts/openapi.json`, the public contract from TASK-05. The frontend must never use
`contracts/openapi-gateway.json` (internal; enforced by `src/testing/boundary.test.ts`). The `frontend` job in
`ci-fast.yml` regenerates the schema and fails if it differs from the committed file.

The client wrapper (`src/api/client.ts`) adds `X-CSRF-Token` (from the readable `__Host-rf_csrf` cookie) to every
non-safe method and never to reads. `src/api/errors.ts` turns any failed call, transport failure or non-JSON body
into an `ApiRequestError` that carries only the display error (code, retryable, request ID).

## Session

`src/auth/session.tsx` reads the session from `GET /v1/me` (cookie only, nothing in web storage). 401 means signed
out and shows a Sign in link to `/auth/login` (a full navigation to the identity provider). Any other failure
shows an explicit session error. Sign out posts `/auth/logout` with the CSRF header and, on 204, drops every cached
read except the session itself. A failed sign out leaves the user signed in and says so. Query keys carry tenant
and principal (`src/api/queryKeys.ts`).

## Live and not connected menus

Bound to endpoints the API implements (API-002, 041, 042, 045, 049):

| Menu | Route | Data |
|---|---|---|
| Overview | `/` | `GET /health/ready`, `GET /v1/runs` (counts carry window and sample size) |
| Run Explorer | `/runs`, `/runs/:id` | `GET /v1/runs` (status filter, search, cursor), `GET /v1/runs/{id}`, `GET /v1/runs/{id}/commands` |
| Mission Control | `/runs/:id/mission` | run snapshot plus `GET /v1/runs/{id}/events` (SSE) |

The event stream (`src/features/runStream.ts`) resumes after the snapshot's `last_event_sequence`, applies only the
next contiguous sequence, replays through `Last-Event-ID` while the browser retries, and takes a new snapshot with
backoff and jitter when the browser gives up, on a gap, on `stream.snapshot_required` or when the cursor keeps
failing. It stops on `AUTH_EXPIRED`, `PERMISSION_REVOKED`, `SESSION_REVOKED` or a 401/403/404 snapshot.

All other menus keep the "Not yet connected" state with no data. Where the contract has a parameterless list
endpoint, a "Check endpoint" button calls it once and shows the backend's real answer (status, error code,
request ID). The Overview cards for approvals and connector health are not connected for the same reason.

## Tests

`npm test -- --run` runs Vitest against contract-typed fixtures (`src/testing`, dev only). `npx playwright test`
runs the shell tests (no backend) against the production build. With `E2E_BASE_URL` set to the Compose ingress
(one origin serving app and API), the `stack` project runs `e2e/stack/anonymous.spec.ts` and, when `E2E_USER` and
`E2E_PASSWORD` name a seeded identity-provider user, the `stack-auth` project runs `e2e/stack/auth.*.spec.ts`.
These stack specs have not run locally: no Compose stack with the API and frontend is available yet.

## Test fixtures

`src/testing/**` is dev and test only. Enforced by the ESLint `no-restricted-imports` rule,
`src/testing/boundary.test.ts` and `scripts/check-dist.mjs` (run by `npm run build`).
