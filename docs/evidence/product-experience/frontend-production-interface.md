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
| 10 | CSP | See "CSP" below. |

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

Current edge header: `Content-Security-Policy: default-src 'self'; frame-ancestors 'none'`. There is no `script-src`, `style-src`, `img-src`, `font-src` or `connect-src`, so each falls back to `'self'`.

Evidence (`frontend/e2e/csp.spec.ts`, Chromium, production build served by `vite preview` with that exact header, set in `frontend/vite.config.ts` `preview.headers`):

- `dist/index.html` has no inline script or inline style, one module script and one stylesheet from `/assets`.
- No `eval` or `new Function` in `dist/assets/*.js`. No external origin is fetched (the only `http(s)://` strings in the bundles are XML namespaces, error-message links and comments). No web fonts, no `data:` or `blob:` URL is needed.
- 20 routes (all menus, every detail route, an unknown path) plus the command palette and the shortcuts dialog produce no `securitypolicyviolation` event and no CSP console error, with one exception below.
- `connect-src 'self'` covers the same-origin REST and SSE calls. React `style={{...}}` props are set through CSSOM and are not blocked.

**One violation, needs a decision.** `style-src-elem` blocks an inline `<style>` element that `react-remove-scroll` (a dependency of `@radix-ui/react-dialog` and the dropdown menu, via `react-style-singleton`) appends to `<head>` whenever a modal opens. Reproduced on `/approvals/a1` (Drawer). Console text: "Applying inline style violates the following Content Security Policy directive 'default-src 'self''". Effect: the modal opens and works, but the body scroll lock is not applied (`getComputedStyle(document.body).overflow` stays `visible`). No script is affected. The injected CSS contains scrollbar-gap pixel values, so a `sha256-` hash would change per browser and per scrollbar width, and Caddy cannot add a per-request nonce without templating. Options for the owner:

1. Keep the policy as is and accept the lost scroll lock (current behaviour, test documents it).
2. Add `style-src 'self' 'unsafe-inline'`. This only relaxes inline style, `script-src` stays `'self'`, and `frame-ancestors 'none'` stays. This is the smallest relaxation that restores the behaviour. Not applied: a CSP change is SRE and security owned (SEC-55, SEC-97).

The frontend does not need `script-src 'unsafe-inline'`, `'unsafe-eval'`, or any external origin.

Mutation proof: adding `<script>window.__m=1</script>` to `frontend/index.html` makes `npx playwright test csp` fail with `script-src-elem blocked inline at http://127.0.0.1:4173/`. Removing it restores the pass. Only `style-src-elem` violations are allow-listed in the test.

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
- **`style-src-elem` exception** is unchanged. Resolving it needs a deploy-side decision (nonce or replacing the scroll lock), which is outside frontend ownership. The test filter only ignores that one directive and is listed in options 1 to 3 above.
