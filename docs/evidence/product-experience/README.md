# Product experience frontend evidence

Scope: the 13 approved menus of the RelayForge console in `frontend/`, plus this evidence record. Branch `feat/product-experience`, local only (not pushed). `docs/TASKS.md`, `contracts/`, `backend/` and CI were not edited.

## Status

| Task | Status |
| --- | --- |
| TASK-29 Frontend shell, generated client, auth, read views for the 13 menus | FRONTEND_CODE_COMPLETE_INTEGRATION_UNVERIFIED |
| TASK-38 Approval Inbox and Mission Control UI | FRONTEND_CODE_COMPLETE_INTEGRATION_UNVERIFIED |
| TASK-43 Remaining menu slices | FRONTEND_CODE_COMPLETE_INTEGRATION_UNVERIFIED |
| TASK-57 Context Inspector | FRONTEND_CODE_COMPLETE_INTEGRATION_UNVERIFIED |

None of these is VERIFIED. Every test in this record runs against synthetic fixtures (Vitest fake backend under `src/testing`, Playwright route interception under `e2e/fixtures.ts`). No run against a real backend, the Compose stack, `ci-browser` or `ci-release` has happened. See [endpoint-dependencies.md](endpoint-dependencies.md).

## Live acceptance preparation (task-frontend-finalization FEAT-002)

Candidate SHA: not published. Live specs are in `frontend/e2e/stack/auth.*.spec.ts` and are not mocked: no `page.route`, no `fixtures.ts`, no recorded replay. Nothing ran against a live stack, so no menu is INTEGRATION_VERIFIED. Runbook, env vars and the behavior to operation id table: [live-acceptance-runbook.md](live-acceptance-runbook.md). Status per menu: [menu-status.md](menu-status.md). Comments to post: [pr28-finalization-comments.md](pr28-finalization-comments.md). Measured: vitest 403 passed, Playwright shell project 218 passed, `npx playwright test --list` with E2E_BASE_URL, E2E_USER and E2E_PASSWORD set enumerates 72 `stack-auth` tests in 7 files plus 4 `stack` (anonymous) tests in 1 file (76 in 8 files together). None ran against a stack.

## Verification status (FEAT-003 of task-product-experience-2)

Measured in a local sandbox run, Node 22.23.4, branch `feat/product-experience`. Nothing below ran against a real backend.

### Status vocabulary

- IMPLEMENTED: code exists and passes fixture-based tests. Not run against a backend.
- INTEGRATION_VERIFIED: exercised against a real backend or the Compose stack. No menu has this status.
- REVIEW_PENDING: waiting for an independent review. All menus.
- BLOCKED: cannot proceed in this sandbox. Applies to real-backend verification.

### Per-menu status

All 13 menus: IMPLEMENTED (fixture tests), not INTEGRATION_VERIFIED, REVIEW_PENDING (Independent Goldfish/EGM review: PENDING_INDEPENDENT_REVIEW). Real-backend verification: BLOCKED (see below).

| Menu | Status | Evidence |
| --- | --- | --- |
| UI-M01 Overview | IMPLEMENTED, REVIEW_PENDING, real backend BLOCKED | `overview.test.tsx`; axe 0 violations light and dark; 4 screenshots |
| UI-M02 Mission Control | IMPLEMENTED, REVIEW_PENDING, real backend BLOCKED | `mission.test.tsx`, `src/sse/sse.test.ts`; axe; screenshots |
| UI-M03 Workflow Studio | IMPLEMENTED, REVIEW_PENDING, real backend BLOCKED | `studio.test.tsx` (20 tests incl. run gating); axe; screenshots |
| UI-M04 Forge Registry | IMPLEMENTED, REVIEW_PENDING, real backend BLOCKED | `registry.test.tsx`; axe; screenshots |
| UI-M05 Agent Profiles | IMPLEMENTED, REVIEW_PENDING, real backend BLOCKED | `agents.test.tsx`; axe; screenshots |
| UI-M06 Governance Center | IMPLEMENTED, REVIEW_PENDING, real backend BLOCKED | `governance.test.tsx`; axe; screenshots |
| UI-M07 Approval Inbox | IMPLEMENTED, REVIEW_PENDING, real backend BLOCKED | `approvals.test.tsx`; axe; screenshots |
| UI-M08 Run Explorer | IMPLEMENTED, REVIEW_PENDING, real backend BLOCKED | `runs.test.tsx`; axe; screenshots |
| UI-M09 Context Inspector | IMPLEMENTED, REVIEW_PENDING, real backend BLOCKED | `context.test.tsx`; axe; screenshots |
| UI-M10 Evaluation Lab | IMPLEMENTED, REVIEW_PENDING, real backend BLOCKED | `evaluations/index.test.tsx`; axe; screenshots |
| UI-M11 Operations | IMPLEMENTED, REVIEW_PENDING, real backend BLOCKED | `operations/index.test.tsx`; axe; screenshots |
| UI-M12 Documentation | IMPLEMENTED, REVIEW_PENDING, real backend BLOCKED | `docs/index.test.tsx` (no raw HTML, only http(s) links); axe; screenshots |
| UI-M13 Settings | IMPLEMENTED, REVIEW_PENDING, real backend BLOCKED | `settings/index.test.tsx`, `session/signout.test.tsx`; axe; screenshots |

### Commands run and results

| Command | Result |
| --- | --- |
| `npm run gen:api` | no diff in `src/api/generated` |
| `npm run typecheck`, `npm run lint` | pass |
| `npx vitest run` | 26 files, 309 tests passed |
| `npm run build` | pass, `check-dist.mjs`: "dist is free of test fixtures" |
| `npm run e2e` (project `chromium`, `e2e/shell.spec.ts`) | 35 passed in 36.4 s |
| `SCREENSHOTS=1` run of `e2e/screenshots.spec.ts` (needs a temporary Playwright config, because `playwright.config.ts` only matches `shell.spec.ts`) | 52 passed, 52 PNGs rewritten in `screenshots/` |

Mocked-network flows: every Playwright test here (`shell.spec.ts`, `screenshots.spec.ts`) uses route-interception fixtures from `e2e/fixtures.ts`. They are fixture-based browser checks of the shell, themes and axe, not end-to-end tests. The `stack` and `stack-auth` Playwright projects in `e2e/stack/` need `E2E_BASE_URL` (Compose) and were not run (NOT_STARTED).

Axe (wcag2a, wcag2aa, wcag21aa, wcag22aa): 0 violations on all 13 menus in light and dark, plus the command palette and help dialog in both themes (part of the 35 passed). Scanned with empty or 501 fixture data only, so populated states were not scanned.

Targeted tests present in Vitest: SSE duplicate, older and other-run events ignored (`sse.test.ts` "ignores duplicates, older events and events of another run"), out-of-order events buffered then applied in order ("buffers a short gap"), gap timeout resync, gap overflow snapshot, `snapshot_required` resync. Tenant isolation: `layout/crossApp.test.tsx` and `session/session.test.tsx` (workspace switch purges cache, aborts in-flight requests). Expired session: `session.test.tsx` "reports unauthenticated on 401", `sse.test.ts` 401 stops the stream. XSS and URL handling: `docs/index.test.tsx` (no script elements, only http(s) hrefs), `api/client.test.ts` (field error text dropped), artifact links use `encodeURIComponent`. Workflow Studio run gating, added in this feature: `studio.test.tsx` "never posts a live run for an unactivated or stale workflow" asserts the live button is disabled and `POST /v1/runs` is not called. The UI gates only live runs on an ACTIVE activation for the published revision. Dry run and shadow need only a published revision and `run:create`. The server re-checks every start.

### Bundle secret scan

Scanned `frontend/dist` (41 files, 1,626,562 bytes) with grep patterns for AWS access keys, PEM private keys, JWT-shaped strings, GitHub tokens, `sk-` keys, Slack tokens, Google API keys, `client_secret` and `VITE_*(SECRET|KEY|TOKEN)` names. No matches. This is a pattern grep, not gitleaks (gitleaks is not installed here; CI `ci-security` runs it).

### Real backend feasibility: BLOCKED

Checked in this sandbox: `docker` and `podman` exist but fail with "could not find a working conmon binary". `psql`, `postgres`, `initdb`, `pg_config` and `temporal` are not installed, and there is no `apt-get`. Python 3.11.15 exists but `fastapi` is not installed (backend needs fastapi, sqlalchemy, psycopg, temporalio 1.9.0). PyPI is reachable (a `pip download` succeeded), so Python packages could be installed, but the backend also needs a Postgres server with RLS roles and a Temporal server, and neither can run here. No attempt was made to download server binaries. Real-backend verification, the Compose-stack e2e and `ci-browser` are therefore BLOCKED and must run in CI or on a machine with Docker.

### Independent review

EGM (Goldfish) independent review: PENDING_INDEPENDENT_REVIEW. No reviewer has been assigned or has reported. Review files `.agents/tasks/task-product-experience/2026-12-02-review-v*.md` are the implementing process's own notes, not an independent review.

### Performance

Only bundle sizes (below, from the earlier build) are measured. Latest build entry chunk: `index-*.js` 388.96 kB (123.53 kB gzip), `operations-*.js` 406.82 kB, `mission-*.js` 265.86 kB, `docs-*.js` 123.63 kB; `dist/` is 1,626,562 bytes. No runtime, Lighthouse or load numbers were measured, so none are claimed.

## Execution plan

| Wave | Feature | Owner scope (files) | Commits |
| --- | --- | --- | --- |
| 0 Foundation | FEAT-001 | `src/api`, `src/session`, `src/sse`, `src/layout`, `src/components`, `src/routes`, `src/theme`, `src/testing` (shared layer) | 349aad7 |
| 1 Package A (runtime) | FEAT-002 | `src/pages/{overview,mission,runs,context}`, `src/testing/{runtimeFixtures,sseFixtures}` | a0966a3, 817cf58, 82313a9, 04b2535 |
| 1 Package B (configuration) | FEAT-003 | `src/pages/{studio,registry,agents,governance,approvals}`, `src/testing/configPages.tsx` | f587cb1, d51d3d3, 891e792, 3da2a23, 2b59320 |
| 1 Package C (quality, ops, docs) | FEAT-004 | `src/pages/{evaluations,operations,docs,settings}` | 364178e, 5709f2e, 46ee2ad, e93bb2a |
| 2 Lead integration | FEAT-005 | `src/layout/*.test.tsx`, `src/api/client.*`, `e2e/`, this folder, two small page fixes (below) | the commit that adds this file |

Waves 1 packages touched disjoint folders. Shared files (`menus.ts`, `router.tsx`) were not edited by packages (lazy page modules, UI-20).

## Checkpoints

`git log --format='%h %s' 349aad7^..HEAD` at the time of writing:

```
2b59320 feat: workflow studio with draft and published revisions, server diff, publish and run eligibility
3da2a23 feat: governance center with policy diffs, access, activations and confirmed revocation
04b2535 feat: Mission Control with live graph, steering, command ack vs applied, approval review and reconcile
e93bb2a feat: evaluation lab with datasets, runs, report, activation panel and feedback review
891e792 feat: agent profiles with immutable version workflows and reference-only credentials
d51d3d3 feat: forge registry with protocol views, secret-reference-only forms, validation evidence and revisions
82313a9 feat: Overview dashboard with polling and truthful unknown states
46ee2ad feat: settings page with identity, members, quotas, retention and audit export
817cf58 feat: Context Inspector showing sanitized metadata with unknown values
f587cb1 feat: approval inbox with exact review, conflict handling and read-back decisions; shared config page kit
a0966a3 feat: Run Explorer with server filters, run detail, actions, commands, artifacts and audit
5709f2e feat: operations page with measured metrics, health and projected states
364178e feat: documentation page with bundled static content from approved docs
349aad7 feat: frontend foundation with session, scoped data layer, SSE client, shared components and lazy page modules
```

## Requirement coverage per menu

Menu ids are from `docs/README.md` and `src/routes/menus.ts`. Cross-cutting requirements covered by the shared layer: UI-38 (display errors keep code, retryable, request id only), UI-49 (query keys scoped by tenant and principal, cache purged on workspace switch), UI-31 (keyboard shortcuts, palette, help dialog), UI-20 (code-split pages), UI-91 (field errors, see below).

| Menu | Route(s) | Implementation | Unit tests |
| --- | --- | --- | --- |
| UI-M01 Overview | `/` | `src/pages/overview` polling tiles, UNKNOWN when unmeasured | `overview.test.tsx` |
| UI-M02 Mission Control | `/mission`, `/runs/:id/mission` | `src/pages/mission` graph, timeline, steering, ack vs applied, approval drawer, reconcile | `mission.test.tsx` |
| UI-M03 Workflow Studio | `/workflows`, `/workflows/:id` | `src/pages/studio` draft, published revisions, server diff, publish | `studio.test.tsx` |
| UI-M04 Forge Registry | `/connectors`, `/connectors/:id` | `src/pages/registry` protocol views, secret references only, validation, revisions | `registry.test.tsx` |
| UI-M05 Agent Profiles | `/agents` | `src/pages/agents` immutable versions, reference-only credentials | `agents.test.tsx` |
| UI-M06 Governance Center | `/governance` | `src/pages/governance` policies, access grants, activations, confirmed revocation | `governance.test.tsx` |
| UI-M07 Approval Inbox | `/approvals`, `/approvals/:id` | `src/pages/approvals` exact review, conflict handling, read-back decisions | `approvals.test.tsx` |
| UI-M08 Run Explorer | `/runs`, `/runs/:id` | `src/pages/runs` server filters, actions, commands, artifacts, audit | `runs.test.tsx` |
| UI-M09 Context Inspector | `/context`, `/runs/:id/context` | `src/pages/context` sanitized metadata, unknown values | `context.test.tsx` |
| UI-M10 Evaluation Lab | `/evaluations` | `src/pages/evaluations` datasets, runs, report, activation, feedback | `index.test.tsx` |
| UI-M11 Operations | `/operations` | `src/pages/operations` measured metrics with window and sample size | `index.test.tsx` |
| UI-M12 Documentation | `/docs` | `src/pages/docs` bundled static content | `index.test.tsx` |
| UI-M13 Settings | `/settings` | `src/pages/settings` identity, members, quotas, retention, audit export | `index.test.tsx` |

Per-requirement endpoint detail is in [endpoint-dependencies.md](endpoint-dependencies.md).

## FEAT-005 changes

- `src/layout/AppShell.test.tsx`: removed the not-connected stub assertions. Now asserts one h1 per menu route, one h1 on the six parameterised routes, and sidebar navigation across all 13 menus.
- `src/layout/crossApp.test.tsx` (new): tenant-switch cache isolation (workspace A data leaves screen and cache), responsive sidebar state at the 768px breakpoint, Tab order and aria-current, accessible dialog behaviour (label, modal, Tab trap, Escape, focus restore).
- `src/api/client.ts`: `DisplayError.fieldErrors` carries `{field, code}` only. Field and code must match a strict character pattern, at most 50 entries, server message text is dropped. UI-91 requires showing field errors but does not say message text is safe, so it is not passed through. No page consumes it yet (so no existing test changed).
- `src/pages/mission/index.tsx`: loading and error states of `/runs/:id/mission` rendered no h1. Added a header in those states only.
- `src/pages/overview/index.tsx`: quick-start links and the Connectors tile pointed at `/studio` and `/registry`, which are not routes. Now `/workflows` and `/connectors`. Link target size fixed (axe target-size).
- `e2e/shell.spec.ts`: stale not-connected assertion replaced, API fixtures installed. `e2e/fixtures.ts` and `e2e/screenshots.spec.ts` added.

## Verification results

All run in `frontend/` on Node 22.23.4.

| Command | Result |
| --- | --- |
| `npm ci` | 0 vulnerabilities |
| `npm run gen:api && git diff --exit-code src/api/generated` | no drift |
| `npm run typecheck` | pass |
| `npm run lint` | pass |
| `npx vitest run` | 24 files, 296 tests passed (at FEAT-005 time; see the newer results above) |
| `npm run build` (tsc, vite build, `scripts/check-dist.mjs`) | pass, "dist is free of test fixtures" |
| `npx playwright install chromium` | succeeded (chrome headless shell 159.0.8154.6) |
| `npx playwright test e2e/shell.spec.ts` | 35 passed |
| `SCREENSHOTS=1 npx playwright test e2e/screenshots.spec.ts` | 52 passed, 52 PNGs |

Fixture boundary: `src/testing/boundary.test.ts` (part of the 296) and `check-dist.mjs` both pass. `e2e/` is not imported from `src/`.

### Accessibility (axe)

`@axe-core/playwright` (already a devDependency; `package.json` unchanged) with tags wcag2a, wcag2aa, wcag21aa, wcag22aa. Zero violations on all 13 menus in light and dark themes, and on the command palette and shortcuts dialog in both themes. Limit: pages were rendered with fixture data (empty lists and 501 responses), so populated tables, graphs, forms and drawers were not scanned. jest-axe is not installed; no axe run exists in Vitest. A first run found two real issues (target-size on the Overview links, fixed above).

### Screenshots

`screenshots/<menu>-<desktop|mobile>-<light|dark>.png`, 13 menus x 1440x900 and 390x844 x 2 themes = 52 files. They show the empty and unavailable states from Playwright route fixtures, which demonstrate layout and theming, not populated data or backend behaviour. Regenerate with `SCREENSHOTS=1 npx playwright test e2e/screenshots.spec.ts` (needs `npm run build` first because the preview server serves `dist`; the Playwright config does this).

### Bundle sizes

Measured from `npm run build` output (Vite, minified, uncompressed / gzip):

| Asset | Size | Gzip |
| --- | --- | --- |
| `index-*.js` (entry) | 385.95 kB | 122.59 kB |
| `index-*.css` | 20.86 kB | 5.08 kB |
| `operations-*.js` | 406.82 kB | 114.67 kB |
| `mission-*.js` | 265.00 kB | 89.50 kB |
| `docs-*.js` | 123.63 kB | 37.54 kB |
| `mission-*.css` | 15.99 kB | 2.70 kB |
| `dist/` total on disk | 1,621,881 bytes | n/a |

No budget is defined in the repository, so no pass or fail is claimed. The Operations chunk is the largest.

## Review findings

Independent Goldfish review status: PENDING_INDEPENDENT_REVIEW. No independent review has been performed. The findings above were found by the implementing agents' own tests and axe.

### Review v1 (2026-12-02) resolution

| # | Finding | Severity | Resolution |
|---|---------|----------|------------|
| 1 | Idempotency key minted per attempt | High | Fixed. `createApiClient` middleware (`src/api/client.ts`, `src/api/idempotency.ts`) binds the key to the intent (method, URL, If-Match, body). A retry after a network error, timeout, 408, 429 or 5xx reuses the key. A definitive response drops it. Covers every write path without per-page edits. Test: `src/api/idempotency.test.ts`. |
| 2 | Approval key rotated on every error | High | Fixed. `approvals/index.tsx` rotates the key only for a definitive response (below 500, not 408 or 429). Also covered by the middleware test. |
| 3 | SSE persistent gap not recovered | Medium | Fixed. `gapTimeoutMs` (default 10 s) starts when an early event is buffered and forces a resync if the gap stays open. Test: `src/sse/sse.test.ts`. |
| 4 | Snapshot 401/403 loops | Medium | Fixed. A 401 or 403 from `fetchSnapshot` closes the stream without retry. 401 also calls `reportUnauthenticated` through `useRunStream`. Test: `src/sse/sse.test.ts`. |
| 5 | Untyped write bodies via `raw()` | Medium | Not fixed, release gate. The generated schema declares no body properties for these endpoints, so the compiler cannot check them, and no backend is available here to confirm names. The assumed names stay listed in `endpoint-dependencies.md` item 2. Confirm against a running backend before merge. |
| 6 | Key-name redaction only | Medium | Fixed for display. `src/api/redaction.ts` also redacts string values shaped like storage URLs, credentialed or presigned URLs, bearer tokens, cloud keys and JWTs, in `redact()` and `toSafeArtifact`. Test: `src/api/idempotency.test.ts`. Approval `material_arguments` stay unfiltered on purpose: the approver must see the exact bound payload, and the server rejects approvals whose material fields cannot be shown safely. Server redaction remains the control. |
| 7 | Weak idempotency fallback | Low | Fixed. `newIdempotencyKey` uses `randomUUID`, then `getRandomValues`, and throws if neither exists. Test: `src/api/idempotency.test.ts`. |

## Known gaps

- No Settings logout: the session provider has no logout and `contracts/openapi.json` defines no logout endpoint (no `/auth` paths), so none was added.
- Field errors are available on `DisplayError.fieldErrors` but forms do not yet render them per field.
- Workspace switching for cookie sessions is not supported by any endpoint (see endpoint-dependencies.md).
- The e2e suite does not exercise populated pages. A Compose-stack run (`E2E_BASE_URL`) is needed for that.

## Final integration status

Base SHA b690bdd, combined candidate SHA NONE yet. Menu statuses are in [menu-status.md](menu-status.md): all 13 menus are IMPLEMENTED and REVIEW_PENDING, none is INTEGRATION_VERIFIED, because no real browser run against a combined backend exists. Test counts are not tracked here (see CI output). The candidate request is Comment B in [pr28-acceptance-comments.md](pr28-acceptance-comments.md). Elephant-Goldfish review: REVIEW_PENDING (no review artifact). Review artifacts will be written to `.agents/tasks/task-frontend-final-integration/<date>-<time>-review.md`.
