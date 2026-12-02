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
`ci-fast.yml` regenerates the schema and fails if it differs from the committed file. Pages are not bound to
live endpoints yet (TASK-29).

## Test fixtures

`src/testing/**` is dev and test only. Enforced by the ESLint `no-restricted-imports` rule,
`src/testing/boundary.test.ts` and `scripts/check-dist.mjs` (run by `npm run build`).

## Not yet connected

All 13 menus are routes. Pages with no bound endpoint show "Not yet connected" and no data. The workspace
switcher and resource search are shown as unavailable. The command palette (navigation targets only,
Ctrl/Cmd+K), the `?` help dialog and the `g` then letter shortcuts are built.
