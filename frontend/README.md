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

Default spec is `openapi/bootstrap.openapi.json`, which declares no endpoints. Until TASK-05 (OpenAPI
generation) is integrated no API call is possible and no endpoint is invented. After integration, run
`gen:api` against the verified contract, commit the regenerated schema and add the page data hooks (TASK-29).

## Test fixtures

`src/testing/**` is dev and test only. Enforced by the ESLint `no-restricted-imports` rule,
`src/testing/boundary.test.ts` and `scripts/check-dist.mjs` (run by `npm run build`).

## Not yet connected

All 13 menus are routes. Pages with no bound endpoint show "Not yet connected" and no data. The workspace
switcher, search, command palette and shortcuts other than `[` are not built and are shown as unavailable.
