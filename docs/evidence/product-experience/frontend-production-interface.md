# Frontend production-build interface (for SRE, PR #29)

Verified on `feat/product-experience` against the real `frontend/dist` produced by `npm run build` (Node 22, `npm ci --ignore-scripts`). Nothing here was run against Caddy or Compose: Docker is not usable in this sandbox, so the Caddy and Compose parts are proposals, marked as such. The frontend owner does not edit `deploy/` or workflows.

## Why ci-browser failed on PR #29

Run 46872505117, job `e2e`, step "Start the stack (every required service must be defined)": `scripts/ci/compose_up.py --require ... caddy frontend` fails because `deploy/compose/compose.yml` at 9ddfaf9 defines no `frontend` service. `verify_stack.py --running ... frontend` would fail next for the same reason.

## The ten items

| # | Item | Value (verified) |
|---|---|---|
| 1 | Node version | `22.19.0` (`frontend/.nvmrc`), `engines.node >=22`. CI uses `actions/setup-node` with `node-version-file: frontend/.nvmrc`. Use `node:22.19.0-<variant>` in the build stage. |
| 2 | Frozen install | `cd frontend && npm ci --ignore-scripts` (uses `package-lock.json`, no lifecycle scripts). |
| 3 | Build command | `cd frontend && npm run build` = `tsc --noEmit && vite build && node scripts/check-dist.mjs`. Warning `MODULE_LEVEL_DIRECTIVE "use no memo"` from `react-compiler-runtime` is harmless. Takes under 1 s after install. |
| 4 | Output | `frontend/dist`: `index.html` plus 40 hashed files in `assets/` (`index-<hash>.js`, `index-<hash>.css`, one chunk per page), 1.7 MB total. All URLs are absolute `/assets/...`, so the app must be served at the origin root (Vite `base` is `/`). `index.html` is the only file that is not content hashed. |
| 5 | Build-time environment | None. No `VITE_*` variable, no secret, no API URL is baked in. `API_PROXY_TARGET` only affects `vite dev` and `vite preview`, not the build. The build stage needs no network after `npm ci`. |
| 6 | API, auth, SSE | Same origin only, relative URLs. `/v1/*` (REST), `/auth/login` (browser navigation, 302 to the IdP), `POST /auth/logout`, `POST /auth/session/rotate`, `/health/ready` and `/health/detail`. `credentials: "same-origin"`. State-changing calls send `X-CSRF-Token` read from cookie `__Host-rf_csrf`. SSE is `fetch` streaming (not `EventSource`) of `GET /v1/runs/{id}/events` with `Accept: text/event-stream` and `Last-Event-ID`, cookie auth, no token in the URL. The proxy must not buffer it (`flush_interval -1` in the existing Caddyfile is enough) and must not compress or cache it. |
| 7 | SPA fallback | See "SPA routes and the fallback" below. |
| 8 | Caching | `/assets/*`: `Cache-Control: public, max-age=31536000, immutable` (names contain a content hash). `index.html` and the fallback response: `Cache-Control: no-cache` (revalidate every load, so a new deploy is picked up at once). API, auth and health responses already send `no-store` from the backend, the proxy must not override it. |
| 9 | Health check | Existing `GET /healthz` on Caddy (200, edge only). For a `frontend` container probe `GET /index.html` expecting 200 and `Content-Type: text/html`. The probe must not depend on the API. |
| 10 | CSP | See "CSP" below. Strict `style-src 'self'` passes. |

Secure context requirement: the app uses `crypto.subtle` (SHA-256 intent fingerprint) and the session cookies are `__Host-` prefixed with `Secure` (`backend/.../auth/router.py:23-25`, `secure=True`). Browsers accept Secure cookies and `crypto.subtle` on `https://` and on `http://localhost`. The CI URL `http://localhost:8080` works. An HTTP-only demo on any other host name (for example `http://192.168.1.5:8080` or `http://relayforge.test:8080`) will not store the cookies, so login will loop and `crypto.subtle` is undefined. Report: demos on a non-localhost origin need TLS (DEPLOYMENT.md open issue 11).

## SPA routes and the fallback

Client routes (React Router, `frontend/src/routes/menus.ts`, `router.tsx`):

`/`, `/mission`, `/workflows`, `/workflows/:id`, `/connectors`, `/connectors/:id`, `/agents`, `/governance`, `/approvals`, `/approvals/:id`, `/runs`, `/runs/:id`, `/runs/:id/mission`, `/runs/:id/context`, `/context`, `/evaluations`, `/operations`, `/docs`, `/settings`, and a catch-all `*` that renders the in-app Not Found page. Any other path (for example `/studio/anything`) therefore also needs `index.html`.

Rule: serve `index.html` with status 200 for every `GET` or `HEAD` that is not one of these.

| Excluded from the fallback | Goes to |
|---|---|
| `/v1/*` | api |
| `/auth/*` | api (`/auth/login`, `/auth/callback`, `/auth/logout`, `/auth/session/rotate`) |
| `/health`, `/health/*` | api |
| `/healthz` | Caddy `respond 200` |
| `/dex/*` | dex |
| `/assets/*` | static files only. A missing file must return 404, never `index.html`, so a stale chunk fails loudly instead of parsing HTML as JavaScript. |

FastAPI docs are disabled (`docs_url=None`, `openapi_url=None`), so the client route `/docs` does not collide with the backend. After login the callback redirects to `/` (303), which must be the SPA.

## CSP

Policy the frontend now runs under with zero violations (one line, exact):

```
default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; connect-src 'self'; object-src 'none'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'
```

**The earlier `style-src-elem` exception no longer applies.** Radix Dialog, Popover, Select and Dropdown Menu pulled in `react-remove-scroll`, which appended an inline `<style>` element on every modal open. The frontend now aliases that package to `frontend/src/shims/react-remove-scroll.tsx` (`vite.config.ts` `resolve.alias`, also applied in vitest by inlining `@radix-ui/*`). The shim renders the same element Radix expects and locks body scroll with the class `rf-scroll-locked`, defined in the bundled stylesheet (`src/styles/index.css`) and toggled by `src/components/useScrollLock.ts` (counted, so nested modals keep the lock until the last one closes). Focus trap, Escape, background `aria-hidden` and focus restore (`useRestoreFocus`) are Radix behaviour and are unchanged. No nonce and no hash are needed, so the static nginx and Caddy setup works as is.

**Note for SRE:** `deploy/caddy/Caddyfile` line 10 can drop `'unsafe-inline'` from `style-src`. The string above is the exact value to send. `frontend/vite.config.ts` (`INGRESS_CSP`, sent by `vite preview`) already sends it, and `e2e/csp.spec.ts` asserts the header equals it. The frontend does not edit `deploy/`; the Caddyfile on `origin/feat/operational-readiness` (71779a0) differs from this string only by `'unsafe-inline'` in `style-src`.

Evidence (`frontend/e2e/csp.spec.ts`, Chromium, production build served by `vite preview` with that header):

- `dist/index.html` has no inline script or inline style, one module script and one stylesheet from `/assets`.
- 20 routes (all menus, detail routes, an unknown path), the command palette and the shortcuts dialog, two drawers (`/workflows` New contract, `/connectors` Register connector) and the approval review drawer on `/approvals/a1` produce no `securitypolicyviolation` event and no CSP console error. The test has no exception list.
- While a drawer is open the test asserts `body.rf-scroll-locked`, computed `overflow: hidden`, Tab stays inside the dialog, Escape closes it, the lock is released and focus returns to the opener.
- Recharts, `@xyflow/react`, motion and Tailwind produced no violation on the routes that render them (`/operations`, `/mission`, `/context`). React `style={{...}}` props are set through CSSOM and are not blocked.
- Mutation proof, run for this change: with the alias disabled, `npx playwright test csp` fails with `style-src-elem blocked inline`. With it restored, 3 of 3 pass. Vitest mutations S1 to S3 in `scripts/mutation-check.mjs` cover the class toggle, nesting and "no inline style element".
- Earlier proof still holds: an inline `<script>` added to `index.html` fails with `script-src-elem`.

## Recommendation: how to serve the build

The approved architecture (DEPLOYMENT.md rows `api` and "Frontend", HLD COMP-03, ADR A1-21) says the api image serves the static assets from a multi-stage build. At 9ddfaf9 that is not implemented: `deploy/docker/backend.Dockerfile` has no frontend stage and the backend has no static mount. ci-browser also now requires a separate running `frontend` service.

Existing approaches:

1. Edge Caddy serves `dist` itself (`file_server`, `try_files {path} /index.html`). No extra container and no second proxy. But then no `frontend` service exists to satisfy `--require ... frontend` and `verify_stack.py --running frontend`, and the Caddy image would need `dist` baked in (a node build stage in `caddy.Dockerfile`).
2. A minimal `frontend` static service behind the existing Caddy.

Recommend 2. It satisfies the ci-browser contract as written, keeps the edge Caddy as the single place for TLS, HSTS and CSP (SEC-55, SEC-97), and keeps the frontend container a read-only, no-secret, `cap_drop ALL` image. It needs no new product: build in `node:22.19.0` (`npm ci --ignore-scripts && npm run build`), copy `dist` into the already pinned `relayforge-caddy` base, and run a tiny Caddyfile with only `file_server` and `try_files` on port 8080 on the `app` network, with no published port. The edge Caddyfile then adds, before the catch-all, a `handle` for everything except the excluded prefixes that does `reverse_proxy frontend:8080`. Sketch only, SRE owns it:

```
@spa not path /v1/* /auth/* /health /health/* /healthz /dex/*
handle @spa { reverse_proxy frontend:8080 }
```

with the frontend Caddyfile:

```
:8080 {
	root * /srv
	@assets path /assets/*
	header @assets Cache-Control "public, max-age=31536000, immutable"
	handle @assets { file_server }
	handle { header Cache-Control "no-cache"; try_files {path} /index.html; file_server }
}
```

Healthcheck: `wget -q -O /dev/null http://127.0.0.1:8080/index.html`. The frontend server must not set its own CSP so the edge header stays the single source. Because the edge `handle` blocks are exclusive, `handle_errors` for 502/503 still applies when `frontend` is down. This deviates from A1-21 (api serves assets), so DEPLOYMENT.md needs an amendment, which is a documentation decision for the owner. Unverified: none of the Caddy snippets above was run.

## Acceptance checklist (run against the served stack, base `http://localhost:8080`)

```
curl -si http://localhost:8080/                         # 200, text/html, Cache-Control: no-cache, CSP header present
curl -si http://localhost:8080/studio/anything          # 200, text/html (same index.html)
curl -si http://localhost:8080/runs/r1/mission          # 200, text/html
A=$(curl -s http://localhost:8080/ | grep -o '/assets/index-[A-Za-z0-9_-]*\.js' | head -1)
curl -sI "http://localhost:8080$A"                      # 200, content-type javascript, Cache-Control: public, max-age=31536000, immutable
curl -si http://localhost:8080/assets/missing-0000.js   # 404, NOT html with 200
curl -si http://localhost:8080/v1/me                    # reaches api: 401 JSON problem body (no session), Cache-Control: no-store, not html
curl -si http://localhost:8080/auth/login               # 302 to /dex/auth, not html
curl -si http://localhost:8080/health/ready             # api readiness JSON, not html
curl -fsS http://localhost:8080/healthz                 # 200
curl -sI http://localhost:8080/ | grep -i content-security-policy   # default-src 'self'; frame-ancestors 'none'
```

Then `E2E_BASE_URL=http://localhost:8080 npx playwright test` (stack projects) from `frontend/`.

## Review follow-up (activation read shape, secure context)

- **`capability_ids` on the activation list is unconfirmed.** API-070 lists `effective_status` and the stale reason, and `capability_ids` is documented only as a POST input (API-071). The backend tree has no `/activations` route to check, and `captures.json` has no activation entry. The gate stays fail-closed: if the list omits `capability_ids`, live is disabled with the reason "does not report its approved capability set". This is intentional and is not relaxed on a guess. Action for the backend owner: confirm that `GET /v1/activations` returns `capability_ids`, or document another read path, then capture a real activation in `captures.json`.
- **Secure-context refusal text** is now rendered by every mutation surface through `secureContextText` (`src/api/errors.ts`), not only Workflow Studio.
- **Mixed activation states** are all named in the live-disabled reason instead of describing only the first item.
- **`style-src-elem` exception** is resolved in the frontend, see "CSP" above.

## Finalization review (frontend)

All results below come from commands run on this branch. Nothing here was run against the Compose stack or a live backend.

- **Production assets.** `npm run check:assets` (`scripts/check-assets.mjs`) scans `dist/` for private keys, bearer tokens, AWS key ids, JWTs, client secrets, password assignments and credentials in URLs, for test fixture strings (including every UUID in `src/testing/realBackend/captures.json`), for source maps, and for absolute or localhost URLs. Result on the current build: 41 files, no findings. Seeded checks on temp copies of `dist/`: an `AKIA...` key, a fixture identity string, a `sourceMappingURL` comment and a `.map` file each make it exit 1. The only absolute URLs in the bundles are documentation, attribution and namespace strings from libraries (listed in the script allowlist), none is fetched. There are no source maps.
- **Same-origin routing.** All API calls go through `createApiClient` with `baseUrl ""` and `credentials: "same-origin"`; the only other paths are the `/auth/login` link and `/health/ready`, `/health/detail`. No absolute API URL exists in `dist/`. Compared read-only with `origin/feat/operational-readiness`: Caddy sends `/v1/*`, `/auth/*`, `/health/*` to the API with SSE buffering off and everything else to nginx, and nginx returns 404 for `/v1`, `/auth`, `/health`, `/dex` instead of the SPA shell, with `try_files $uri /index.html` for app routes. This matches what the frontend needs. No mismatch found. The frontend never calls `/dex/*` itself (the login link goes through `/auth/login`). The only difference to the frontend's own header is `'unsafe-inline'`, covered above.
- **Cache isolation.** `src/session/cacheIsolation.test.tsx` proves query keys carry workspace and principal ids, and that the cache holds nothing of the old session after a confirmed workspace switch (including a workspace A response that arrives after the switch), a principal change and session expiry. Existing tests already cover logout, stream closing and pending intent keys. **One real leak was found and fixed:** when the identity re-read (`GET /v1/me`) returned 401, the status became unauthenticated but the query cache of the expired session was kept in memory. `SessionProvider` now calls `sessionScope.reset()` on that path (mutation I4 proves the test fails without it). The data was not rendered, because queries are disabled when unauthenticated.
- **SHA-256 fingerprinting.** No change to `src/api/idempotency.ts` or `errors.ts`. Its tests pass (part of the 403) and mutation C4 (fail closed without SubtleCrypto) is still caught.
- **Regression mutations.** `npm run mutation-check` reports 28 of 28 detected (the existing 20 plus S1 to S3 for scroll lock and I1 to I5 for cache isolation). Report: `regression-revert-proof.md`.
- **Accessibility and responsive.** `e2e/a11y.spec.ts` runs axe (WCAG 2.0 A/AA, 2.1 AA, 2.2 AA) for all 13 menus in the empty state (identity and empty lists only, as in `e2e/fixtures.ts`; no data is invented) and the error state (every data endpoint answers 500), plus the two drawers, the approval review drawer, the command palette and the help dialog, in light and dark themes at 1280, 768 and 375 px. 178 tests, zero axe violations of any impact, and no horizontal page overflow. Overflow found and fixed: Run Explorer filter inputs at 768 px (`w-full min-w-0`), Documentation grid column and long unbroken code and path strings at 768 and 375 px, and tab lists on Governance and Settings at 375 px (`flex-wrap`). Populated states with real data were not exercised in the browser because no real backend data was available; those render paths are covered by the vitest page tests only.
- **Totals.** Vitest 403 passed (396 before), Playwright shell project 218 passed (37 shell, 3 csp, 178 a11y), typecheck, lint, `gen:api` with no drift in `src/api/generated`, build and `check:assets` pass. `origin/chore/ci-strategy` is still at b690bdd, so there was nothing to merge.
