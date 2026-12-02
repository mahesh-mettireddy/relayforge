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
non-safe method and never to reads.

## Session

`src/session/SessionProvider.tsx` reads the session from `GET /v1/me` (cookie only, nothing in web storage). 401
shows a Sign in link to `/auth/login` (a full navigation to the identity provider). Any other failure shows an
explicit state. Sign out (`src/auth/SessionControl.tsx`) posts `/auth/logout` with the CSRF header and, on 204,
purges every cached read and returns to the signed-out state. A failed sign out leaves the user signed in and says so.

## Tests

`npm test -- --run` runs Vitest against contract-typed fixtures (`src/testing`, dev only). `npx playwright test`
runs the shell tests (no backend) against the production build. With `E2E_BASE_URL` set to the Compose ingress
(one origin serving app and API), the `stack` project runs `e2e/stack/anonymous.spec.ts` and, when `E2E_USER` and
`E2E_PASSWORD` name a seeded identity-provider user, the `stack-auth` project runs `e2e/stack/auth.*.spec.ts`.
These stack specs have not run locally: no Compose stack with the API and frontend is available yet.

## Test fixtures

`src/testing/**` is dev and test only. Enforced by the ESLint `no-restricted-imports` rule,
`src/testing/boundary.test.ts` and `scripts/check-dist.mjs` (run by `npm run build`).
