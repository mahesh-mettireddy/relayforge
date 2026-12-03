# Live acceptance runbook

Purpose: run the real-stack Playwright specs against a candidate SHA. Nothing in this runbook has been executed against a live stack yet (none is available, see `live-backend-attempt.md`). The shell suite, which uses route interception, is not live acceptance and is never counted here.

## Inputs

| Variable | Needed for | Meaning |
|---|---|---|
| `E2E_BASE_URL` | `stack` and `stack-auth` projects | One ingress origin that serves the app and the API (Caddy, port 8080 or its TLS front). |
| `E2E_USER`, `E2E_PASSWORD` | `stack-auth` | A provisioned identity-provider user with a workspace membership and grants. Without them `stack-auth` is not created and CI records NOT_STARTED. |
| `E2E_ALLOW_MUTATION=1` | tests that change data | Opt in. Without it the mutating tests skip with a reason. |
| `E2E_CONNECTOR_JSON` | connector register test | A valid body for api_011 (disposable connector). The tests do not invent one. |
| `E2E_PUBLISH_CONTRACT_ID` | publish test | A contract that has a valid draft (api_026). |
| `E2E_APPROVAL_ID` | approval decision test | A disposable pending approval (api_052). |
| `E2E_CANCEL_RUN_ID` | cancel test | A disposable non-terminal run (api_044). |
| `LIVE_SCREENSHOTS=1` | `stack-screenshots` | Use a synthetic stack with populated views. Writes post-login PNGs to `docs/evidence/product-experience/screenshots/live/`. |
| `LIVE_PERF=1` | `stack-perf` | Use a synthetic stack with a readable run and working events stream. Writes `docs/evidence/product-experience/perf-live.json`. |

## Commands

```
git fetch origin && git checkout <candidate-sha>     # record the exact SHA in menu-status.md
cd frontend && npm ci --ignore-scripts && npx playwright install chromium
E2E_BASE_URL=https://<ingress> E2E_USER=... E2E_PASSWORD=... npx playwright test            # stack + stack-auth
E2E_BASE_URL=... E2E_USER=... E2E_PASSWORD=... LIVE_SCREENSHOTS=1 LIVE_PERF=1 npx playwright test --project stack-screenshots --project stack-perf
E2E_BASE_URL=https://127.0.0.1:1 E2E_USER=u E2E_PASSWORD=p npx playwright test --list      # enumerate only
```

## How to read a result

- A stack-auth test first checks its preconditions. If the stack does not serve an operation (404, 405, 501) or the demo data is absent, the test is skipped and the reason names the operation id or the missing seed. The `[live-guard]` reporter (`e2e/support/liveGuard.ts`) prints every skip with its reason and fails the run when no stack-auth test passed.
- A skip is not acceptance. A menu may be called INTEGRATION_VERIFIED only when the specs that cover it passed (not skipped) on a recorded SHA.
- Sign-in failure (stack unreachable, wrong credentials) fails the test. It never skips.
- Verified locally: with `E2E_BASE_URL=https://127.0.0.1:1`, `auth.session-lifecycle` and `auth.config` specs fail at sign-in (`net::ERR_UNSAFE_PORT`). They do not pass.

## Behavior to spec to operation ids

| Required behavior | Spec (`frontend/e2e/stack/`) | Backend operations needed |
|---|---|---|
| Login, logout, server session ends | `auth.session.spec.ts`, `auth.session-lifecycle.spec.ts` | api_004, OIDC login and logout routes |
| Session expiry | `auth.session-lifecycle.spec.ts` | api_004 (401 after cookies drop) |
| CSRF refusal | `auth.session-lifecycle.spec.ts` | api_011 |
| Workspace switch and isolation | `auth.session-lifecycle.spec.ts` | api_005, api_041, api_042, `X-Workspace`, two memberships for the user |
| Connector register and validate | `auth.config.spec.ts` | api_010, api_011, api_014 |
| Workflow revisions and publication | `auth.config.spec.ts` | api_020, api_023, api_026 |
| Activation validity | `auth.config.spec.ts` | api_070 (response schema is empty in the contract), api_071 |
| Capabilities | `auth.config.spec.ts` | api_015 (response schema is empty in the contract) |
| Shadow outcomes | `auth.runs.spec.ts` | api_040, api_041, api_042 |
| Exact approval details, decision | `auth.runs.spec.ts` | api_050, api_051, api_052 |
| Governed execution, independent verification | `auth.runs.spec.ts` | api_041, api_042, api_046 |
| Mission Control graph and durable timeline | `auth.runs.spec.ts` | api_042, api_045, api_046 |
| Context Inspector provenance, token usage | `auth.runs.spec.ts` | api_047 |
| SSE connect, reconnect, replay, resync | `auth.runs.spec.ts` | api_045 |
| Pending versus applied commands | `auth.runs.spec.ts` | api_043, api_049 |
| Cancellation | `auth.runs.spec.ts` | api_044 |
| Failure and reconciliation | `auth.runs.spec.ts` | api_046, api_055 |
| Audit evidence | `auth.runs.spec.ts` | api_090 (UI export uses api_091, api_092) |
| Evaluation evidence | `auth.runs.spec.ts` | api_063 (api_062 to create) |
| Full journey (Connect to Evaluate outcomes) | `auth.runs.spec.ts` last test | api_010, api_020, api_041, api_042, api_050, api_070, api_063 |
| Populated screenshots, 13 menus | `auth.screenshots.spec.ts` | api_004 plus each menu's reads |
| axe, populated, error, dialog, both themes | `auth.a11y.spec.ts` | api_041, api_047 and each page's reads |
| Navigation timing, LCP, interaction latency, SSE first state | `auth.perf.spec.ts` | api_041, api_045 |

Known gaps that make tests skip today: api_070, api_071, api_015 have empty response schemas in `contracts/openapi.json`, so tests do not construct activation payloads or capability ids. The full journey needs a seeded chain of records. CI identity provisioning (section "CI identity provisioning" in `docs/operations/INTEGRATION_FINDINGS.md` on `origin/feat/operational-readiness`) has no entry point yet.
