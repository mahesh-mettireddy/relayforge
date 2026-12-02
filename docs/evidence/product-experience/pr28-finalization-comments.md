# PR #28 finalization comments

Drafts only. Nothing was posted. Candidate SHA: not published. Superseded by `pr28-quality-checkpoint-comments.md` (stale: Comment B point 4 and the CI identity blocker, which `origin/feat/operational-readiness` 36652f0 has since addressed).

## Comment A: PR #28 state, evidence and blockers

State of `feat/product-experience` (published tip 522f596, with local unpushed commits for live acceptance preparation). Base b690bdd (`origin/chore/ci-strategy`) is merged. `contracts/openapi.json` is unchanged against that base, so generated types did not move.

Evidence measured locally with no backend:

- vitest: 33 files, 403 tests passed.
- Playwright `chromium` project (shell, csp, a11y): 218 passed. This suite intercepts routes and is not live acceptance.
- `gen:api` shows no drift. typecheck, lint and build pass.
- Live specs added: `frontend/e2e/stack/auth.*.spec.ts`, 72 tests in 7 files enumerated for `stack-auth` (plus 4 anonymous `stack` tests). They use no `page.route`, no `fixtures.ts` and no recorded responses. Each first checks its precondition and skips with a reason naming the operation id (for example `api_046 (GET /v1/runs/{id}/actions) is not served`) or the missing seed. A reporter (`e2e/support/liveGuard.ts`) fails a stack-auth run in which no test passed. With an unreachable `E2E_BASE_URL`, the specs failed at sign-in and did not pass.
- Not run: `stack` and `stack-auth` against a live stack, populated screenshots, populated axe, runtime performance. They need a candidate.

Menu status: all 13 menus are IMPLEMENTED and REVIEW_PENDING. None is INTEGRATION_VERIFIED. Live verification of UI-M01 to UI-M11 and UI-M13 is BLOCKED. UI-M12 Documentation has no backend dependency. Details and evidence paths: `docs/evidence/product-experience/menu-status.md`.

Blockers, by operation id:

- api_070, api_071, api_015 have empty response schemas. The UI keeps activation start disabled and no spec invents capability ids or activation fields.
- api_046, api_047, api_050 to api_055, api_063, api_090 and the connector, contract and policy operations (api_010 to api_026, api_030 to api_037) are not served at b690bdd.
- api_005 and a cookie-session workspace switch are missing, so workspace isolation tests skip.
- No CI identity provisioning entry point (see Comment B), so `stack-auth` cannot run in CI.
- A combined candidate with a `frontend` service is requested and not published.

Independent review: REVIEW_PENDING. No official review artifact exists.

## Comment B: SRE on PR #29

Findings for the frontend ingress, read from `origin/feat/operational-readiness` at 2a5774f.

1. CSP. `deploy/caddy/Caddyfile` line 10 sends `style-src 'self' 'unsafe-inline'`. The frontend no longer needs it. The only inline style source was the `react-remove-scroll` style element, now replaced by a shim, and the strict-CSP Playwright test (`e2e/csp.spec.ts`) passes with open dialogs and drawers. Replace the directive with exactly `style-src 'self'`. Full header value after the change: `default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; connect-src 'self'; object-src 'none'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'`. Sampling by the frontend owner covers the app in a production build served by `vite preview`, not through your Caddy, so please confirm in your stack.
2. dist asset scan. `npm run build` runs `scripts/check-dist.mjs`, and `npm run check:assets` scans `frontend/dist`. Both pass on the current build. The scan fails on a seeded secret in a temporary copy (tested in FEAT-001).
3. Routing review. `deploy/frontend/nginx.conf` returns 404 for `/(v1|auth|health|dex)` and serves `/assets/` with `immutable` caching and `index.html` with `no-cache`. This matches `frontend-production-interface.md`. A missing `/assets/*` file must stay a 404. Caddy sends `/v1/*`, `/auth/*`, `/health/*` to the API with `flush_interval -1`, which SSE on `/v1/runs/{id}/events` needs. No change requested.
4. CI identity blocker acknowledged. `docs/operations/INTEGRATION_FINDINGS.md` section "CI identity provisioning" states there is no provisioning entry point, so `ci-browser` cannot sign in. The `stack-auth` Playwright project is therefore NOT_STARTED in CI. It will be created as soon as `E2E_USER` and `E2E_PASSWORD` are provided by a working provisioning step. The frontend does not need `check_ci_identity.py` to change.
5. Not claimed. No live run through Caddy has happened, so no menu is INTEGRATION_VERIFIED. Runbook: `docs/evidence/product-experience/live-acceptance-runbook.md`.
