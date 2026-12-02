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
