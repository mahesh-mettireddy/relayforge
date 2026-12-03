# PR #28 quality checkpoint comments

Drafts only. Nothing was posted. Candidate SHA: not published (no combined candidate branch with a `frontend` service exists). Heads inspected with `git fetch` before writing: `origin/chore/ci-strategy` b690bdd, `origin/feat/contract-typed-v2` 186faba (PR #39), `origin/feat/operational-readiness` 36652f0 (PR #29), `origin/feat/identity-provisioning` 3f9d9cb (PR #38). This file replaces `pr28-finalization-comments.md` as the source for posting. Comment A carries the content of its Comment A that is still accurate. Its Comment B is superseded by Comment B below.

## Comment A: PR #28 state, evidence and blockers

State of `feat/product-experience`. The base b690bdd (`origin/chore/ci-strategy`) is merged and `contracts/openapi.json` is unchanged against it, so generated types did not move and `gen:api` shows no drift. Local commits above the published tip are not pushed. A semantic review of the previous head (kept in `docs/evidence/product-experience/reviews/`) returned NEEDS_CHANGES with six findings. This checkpoint addresses them:

1. Live guard. A spec file with one pass and many reasoned skips (for example 1 of 14 in `auth.runs.spec.ts`) no longer passes. Skips may not exceed passes in any file, and `auth.session`, `auth.session-lifecycle`, `auth.config` and `auth.runs` have declared minimum pass counts (`MIN_PASSES` in `frontend/e2e/support/liveGuard.ts`). Unit tests: `src/e2e-support/liveGuard.test.ts`.
2. Scroll lock shim. `src/shims/react-remove-scroll.tsx` again compensates for the vanished scrollbar and blocks wheel and touch scrolling outside the open dialog (the dialog content passed as a shard, and nested dialogs, stay scrollable). It uses a bundled CSS class plus a CSSOM custom property, so `style-src 'self'` holds. Tests: `src/components/scrollLock.test.tsx`.
3. Ingress CSP. Not changed here (`deploy/` is not frontend scope). See Comment B.
4. Session expiry. A 401 from any query or mutation now purges the session through the query cache and mutation cache subscriptions in `SessionProvider.tsx`. Before, only the identity re-read, `useApiQuery`'s mounted observers and `useApiMutation` did. Tests: `src/session/unauthenticatedPurge.test.tsx` (raw `useQuery` and `useMutation`).
5. Mutation check. 42 mutations, all caught (was 28). The new ones cover the live guard rules, `check-assets.mjs`, `check-ingress-csp.mjs`, the scroll lock additions and the central 401 purge. Their guards are `src/e2e-support/scripts.test.ts` and the tests named above.
6. Spec count. `npx playwright test --list` enumerates 72 `stack-auth` tests in 7 files and 4 `stack` tests in 1 file. The earlier claim of 76 `stack-auth` tests is withdrawn in README, `menu-status.md` and the finalization comments.

Local evidence for this commit, no backend: `gen:api` no drift, typecheck, lint, vitest (36 files, 425 tests), mutation check 42 of 42, build, `check:assets`, Playwright `chromium` project (218 passed, shell routes are intercepted so this is not live acceptance), regex secret scan of the diff and `dist` (gitleaks is not installed). Not run: `stack` and `stack-auth` against a live stack, populated screenshots, populated axe, runtime performance, docker builds.

Menu status: all 13 menus are IMPLEMENTED and REVIEW_PENDING. None is INTEGRATION_VERIFIED, and menus UI-M01 to UI-M11 and UI-M13 are BLOCKED on operations that the integration SHA does not serve. UI-M12 Documentation has no backend dependency. Per menu evidence: `docs/evidence/product-experience/menu-status.md`.

Blockers, by operation id:

- api_070, api_071 and api_015 have empty response schemas at b690bdd. The UI keeps activation start disabled and no spec invents capability ids or activation fields. PR #39 types them.
- api_046, api_047, api_050 to api_055, api_063, api_090 and the connector, contract and policy operations (api_010 to api_026, api_030 to api_037) are not served at b690bdd.
- api_005 and a cookie-session workspace switch are missing, so workspace isolation specs skip.
- A combined candidate with a `frontend` service is requested and not published.

Independent review: REVIEW_PENDING. No official review artifact exists beyond the semantic review noted above.

## Comment B: SRE on PR #29, Caddy Content-Security-Policy

Please change the Content-Security-Policy header in `deploy/caddy/Caddyfile` (line 10 on `feat/operational-readiness` at 36652f0) to exactly this line:

```
Content-Security-Policy "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; connect-src 'self'; object-src 'none'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'"
```

The only difference from 36652f0 is that `style-src 'self' 'unsafe-inline'` becomes `style-src 'self'`. The frontend no longer needs `'unsafe-inline'`: the only inline style source was the `<style>` element that `react-remove-scroll` injects, which a shim now replaces, and `frontend/e2e/csp.spec.ts` passes with open drawers and dialogs, zero `securitypolicyviolation` events on 20 routes, against `vite preview` sending the same header (`INGRESS_CSP` in `frontend/vite.config.ts`).

Check to run after the change, from `frontend/`: `npm run check:ingress-csp -- ../deploy/caddy/Caddyfile` (path argument optional, default is `../deploy/caddy/Caddyfile`). It compares the Caddyfile header with `INGRESS_CSP` and exits 0 on a match, 1 on a mismatch (prints both strings), 2 when a policy cannot be read. Today it exits 1 against 36652f0 and against the Caddyfile in the `feat/product-experience` tree (`default-src 'self'; frame-ancestors 'none'`). Please add it to CI so the two strings cannot drift. The frontend does not claim a proven strict CSP through Caddy until a stack run confirms it.

Other findings, still accurate at 36652f0, no change requested:

- `deploy/frontend/nginx.conf` returns 404 for `/(v1|auth|health|dex)`, serves `/assets/` with `immutable` caching and a 404 for a missing file, and `index.html` with `no-cache`. This matches `frontend-production-interface.md`.
- Caddy sends `/v1/*`, `/auth/*`, `/health/*` to the API with `flush_interval -1`, which SSE on `/v1/runs/{id}/events` needs.
- `docs/operations/INTEGRATION_FINDINGS.md` now documents CI identity provisioning (`scripts/ci/provision_ci_identity.py`). The earlier frontend note that no provisioning entry point exists is withdrawn. The frontend has not yet run `stack-auth` against it. The project is created only when `E2E_BASE_URL`, `E2E_USER` and `E2E_PASSWORD` are set, so please confirm the CI job passes the seeded credentials through.

## Comment C: Principal, PR #39 binding readiness and candidate request

Assessment of `origin/feat/contract-typed-v2` at 186faba (its `contracts/openapi.json` is byte-identical to 1154a8d): 72 operations (66 before, new api_006, api_007, api_017, api_027, api_028, api_117), 177 schemas (89 before), no operation removed or moved. Per-operation impact: `docs/evidence/product-experience/endpoint-coverage-matrix.md`, section "PR #39 typed contract".

The frontend binding is ready. It is prepared locally on `feat/product-experience-typed-v2` (merge of `origin/feat/contract-typed-v2` into `feat/product-experience`, plus one binding commit a5a6062), not pushed. On that branch: typecheck, lint, vitest (430 tests), mutation check (43 of 43), build, `check:assets`, `gen:api` without drift and Playwright `chromium` (218) all pass. `feat/product-experience` stays on the b690bdd contract so PR #28 does not depend on #39.

What the typed contract changed in the frontend:

- The merged tree failed typecheck with 29 errors in 14 files. They are fixed by typed query enums (activation status, capability effect class, connector protocol and lifecycle, membership status, feedback review state), typed request bodies, typed secret references, `principal_ref` as `{issuer, subject}` (a cast was removed), activation `scope` as `{modes}`, required `from` and `to` on audit export, feedback `kind` as an enum, quotas as four nullable fields and budget ceilings as decimal strings.
- One break the type checker could not see: the contract diff endpoint takes revision numbers, and the Compare tab sent revision ids. It now sends `revision_no`.
- Free-form JSON forms (connector config, policy rules, contract drafts, model profile, prompt version) are typed at one boundary (`jsonBody` in `src/api/operations.ts`) after an object check. The server still validates their members and the page shows its 422 field errors.
- Not bound: api_006 (the frontend keeps its `X-Workspace` probe), api_017, api_027, api_028, api_117. api_007 was already used. NOT_IN_SPEC (section 5.9): model compatibility runner, policy outcome preview, run steps list, tenant event stream, global search and capability enablement stay absent or unavailable.
- Backend handlers for the new operations are not implemented at any inspected head, so none of them can be exercised live.

Requests: (1) Publish a candidate SHA that contains #39 (or the decision to merge it) together with the backend, SRE (#29 with the Comment B header and #38 provisioning) and a `frontend` service, and tell me when `feat/contract-typed-v2` is merged so I can rebase the binding commit onto the new base and push it. (2) If #39 changes `contracts/openapi.json` again, tell me, because the binding branch is generated from 1154a8d and 186faba only. (3) Confirm that api_006 should become the workspace switch call, or that the `X-Workspace` probe on `GET /v1/me` should stay.
