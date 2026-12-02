# Drafted comments for PR #28 and PR #29 (acceptance)

Status: drafted, not posted.

## Comment A: Frontend production-build interface for SRE (PR #29)

ci-browser run 46872505117 fails in the `e2e` job at "Start the stack (every required service must be defined)": `compose_up.py --require ... caddy frontend` finds no `frontend` service in `deploy/compose/compose.yml` at 9ddfaf9, and `verify_stack.py --running ... frontend` would fail next. The frontend side of the contract, verified against a real `frontend/dist`, is in `docs/evidence/product-experience/frontend-production-interface.md`. Summary:

- Build: Node 22.19.0 (`frontend/.nvmrc`), `cd frontend && npm ci --ignore-scripts && npm run build`, output `frontend/dist` (index.html plus 40 hashed files under `/assets`, 1.7 MB, base `/`). No build-time environment variable.
- Runtime: same origin only (`/v1`, `/auth`, `/health`), cookie session, CSRF cookie `__Host-rf_csrf` echoed as `X-CSRF-Token`, SSE by `fetch` on `GET /v1/runs/{id}/events` (no buffering, no token in the URL). Needs a secure context: HTTPS or `http://localhost`. A plain-HTTP demo on another host name will not keep the `__Host-` cookies.
- Serving: any GET that is not `/v1/*`, `/auth/*`, `/health*`, `/healthz`, `/dex/*` or a file under `/assets` returns `index.html` with 200. A missing `/assets/*` file must be 404. `/assets/*` is `immutable, max-age=31536000`, `index.html` is `no-cache`, API responses keep the backend `no-store`. Frontend container probe: `GET /index.html` returns 200 `text/html`.
- Recommendation: a minimal `frontend` static service (node build stage, copy `dist` into the pinned Caddy image, `file_server` with `try_files`, no published port, `app` network) behind the existing edge Caddy, which stays the only place for TLS, HSTS and CSP. It satisfies `--require frontend` and needs no second proxy product. It deviates from A1-21 (api serves the assets), which needs a DEPLOYMENT.md amendment. SRE owns the Dockerfile, Compose service and Caddy wiring. The frontend work does not touch `deploy/` or workflows.
- CSP: the production build runs under `default-src 'self'; frame-ancestors 'none'` with no inline script, eval or external origin (`frontend/e2e/csp.spec.ts`, 20 routes plus two overlays, fails on any violation except one). The one violation: `react-remove-scroll` (Radix Dialog) injects an inline `<style>` when a modal opens, blocked by `style-src-elem`. Modals work but the body scroll lock is lost. Restoring it needs `style-src 'self' 'unsafe-inline'`, which is a security-owner decision. A hash does not work because the CSS embeds scrollbar-gap pixel values.
- Acceptance checklist with curl commands is in the document.

Not verified: the Caddy and Compose snippets in the document were not run (no Docker in this sandbox).

## Comment B: Combined integration candidate request

To: principal engineering commander.

PR #28 (frontend) cannot be accepted in a browser until a real combined stack exists. Please provide the exact branch name and commit SHA of a temporary combined candidate that contains compatible backend changes (#35 db-rfb-hardening, #36 task-34-executor, #37 runtime-composition, #34 task-44-mcp-demo, as appropriate), the frontend from #28 and the SRE changes from #29, including a `frontend` Compose service. PR #28 will not create a competing integration branch.

API binding re-check (origin/chore/ci-strategy is still b690bdd, already merged; `npm run gen:api` shows no drift). `contracts/openapi.json` has 66 operation IDs (api_001 to api_116). All 66 appear in `endpoint-coverage-matrix.md`, and none is missing or unknown. A read-only diff of #35, #36, #37, #34 and #29 against `origin/chore/ci-strategy` shows no change to `contracts/openapi.json`. They change retention, dispatch, entrypoints, DSN and identity config, and MCP capability code under `backend/src`. No new operation ID is needed by the frontend, so no missing operation IDs are recorded. Whether the combined backend serves the operations the view marks UNAVAILABLE (see `menu-status.md`) cannot be known until the candidate exists.

What the frontend needs from the candidate:

1. A Dex disposable identity with tenant membership, created through the approved backend path (no direct database edits by the frontend).
2. Seeded synthetic reconciliation demo records (workflow, revision, runs, approvals, evidence) in that tenant.
3. Typed `Activation` and `Capability` response schemas in `contracts/openapi.json` (today they are untyped, see `endpoint-dependencies.md` item 22). Until then, live run start is disabled when capability classes are unknown.
4. `APP_READY=true` and `HAS_LOGIN=true` browser CI, so the `stack` and `stack-auth` Playwright projects run with `E2E_BASE_URL`, `E2E_USER`, `E2E_PASSWORD`.

On receipt, the frontend will run the stack projects, populated axe and screenshots, and update `menu-status.md`. No menu is INTEGRATION_VERIFIED before then.

## Comment C: Resolution of the four review findings (PR #28)

- A, activation and capability parsing for run gating: commit 713e9a3 (builds on 40a193c). Strict parser `src/pages/studio/activationDto.ts` is used by `runGate.ts` and `detail.tsx`. Unknown or missing capability classes disable live runs. Backend schema dependency recorded as item 22 in `endpoint-dependencies.md`.
- B, expiry gate: commit 713e9a3. Ticking clock `useNow.ts`, the gate is re-evaluated with `Date.now()` on confirm, and `ConfirmDialog` gained `confirmDisabled`.
- C, intent fingerprint: commit 713e9a3. The non-cryptographic hash is removed. SHA-256 only, with `SecureContextRequiredError` outside a secure context.
- D, revert-proof: commit 713e9a3. `scripts/mutation-check.mjs` runs 20 mutations in temporary copies and all are caught (`regression-revert-proof.md`). Two gaps found in the first run were closed with new tests.
- Related delivery: commit 49bf2f1 documents the production-build interface for SRE and adds the strict-CSP Playwright proof (Comment A).

Local checks after these commits: 394 vitest tests passed, Playwright 37 passed, 0 failed, 0 skipped.
