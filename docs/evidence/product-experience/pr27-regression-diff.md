# PR #27 frontend regression diff (auth, session, CSRF, scope, SSE, errors)

Compared `git show 6f620b3:frontend/src/{api,auth}` with the current `frontend/src/{api,session,auth,sse}` (PR #28 structure).
Dispositions: PRESERVED (same behavior, current code), RESTORED (lost or weaker, fixed in this change), INTENTIONALLY_REPLACED (different mechanism, reason given).

| # | PR #27 behavior | Disposition | Current location | Test |
|---|---|---|---|---|
| 1 | Session from `GET /v1/me`; shape validated, bad body rejected (`parseMe`) | PRESERVED | `session/SessionProvider.tsx` `parseMe` | `session/session.test.tsx` |
| 2 | 401 on `/v1/me` shows Sign in, no identity | PRESERVED | `SessionProvider`, `layout/AppShell.tsx` SessionGate | `session.test.tsx`, `regression.test.tsx` |
| 3 | 503/5xx on `/v1/me` is an error or unavailable state, not a sign-in prompt | PRESERVED | `AppShell.tsx` SessionGate | `regression.test.tsx` |
| 4 | HTML 200 (proxy page) is never a session | PRESERVED | `unwrap`/`parseMe` | `regression.test.tsx` |
| 5 | No token or identity in local/sessionStorage or URL | PRESERVED | no storage use | `session.test.tsx` |
| 6 | `X-CSRF-Token` on unsafe methods only, never on reads | PRESERVED | `api/client.ts` | `session.test.tsx`, `regression.test.tsx` |
| 7 | No CSRF header when the cookie is absent | PRESERVED | `api/client.ts` | `regression.test.tsx` |
| 8 | Malformed or empty CSRF cookie value returns no token (old `readCsrfToken` returned null; the current one threw URIError) | RESTORED | `api/client.ts` `readCsrfToken` | `regression.test.tsx` |
| 9 | Cookie name matched exactly (look-alikes ignored) | PRESERVED | `api/client.ts` | `regression.test.tsx` |
| 10 | Logout POST `/auth/logout` with CSRF header; only 204 signs out; failure stays signed in and says so | PRESERVED | `SessionProvider.signOut` | `signout.test.tsx` |
| 11 | Logout drops every cached read and cancels queries | PRESERVED (via `SessionScope.reset`, replaces `dropSessionCache`) | `session/sessionScope.ts` | `regression.test.tsx` |
| 12 | Logout closes open SSE streams (not in PR #27, which had no streams) | PRESERVED (added by PR #28 design) | `SessionScope.registerStream` | `regression.test.tsx` |
| 13 | 401 on a refetch wins over cached data (session ended) | INTENTIONALLY_REPLACED: `useApiQuery` calls `reportUnauthenticated()` on any 401, which resets the scope | `api/hooks.ts` | `regression.test.tsx` |
| 14 | 401 on a mutation ends the session (PR #27 had no mutation hook; session expiry only surfaced on refetch) | RESTORED (new in `useApiMutation`) | `api/hooks.ts` | `regression.test.tsx` |
| 15 | 403 maps to `forbidden`, session kept | PRESERVED | `api/client.ts` `toDisplayError` | `regression.test.tsx`, `hooks.test.tsx` |
| 16 | Error display keeps only code, retryable, request id, retry-after (plus field/code pairs) | PRESERVED (field errors added by PR #28) | `api/client.ts` | `client.test.ts` |
| 17 | Query keys partitioned by tenant and principal | PRESERVED | `api/queryKeys.ts`, `useApiQuery` | `client.test.ts`, `hooks.test.tsx` |
| 18 | `ApiProvider`/`useApi` context | INTENTIONALLY_REPLACED: the client is owned by `SessionProvider` so it can carry the workspace header and the session abort signal | `session/SessionProvider.tsx` | `session.test.tsx` |
| 19 | `RequireSession` wrapper | INTENTIONALLY_REPLACED by `SessionGate` in the app shell (single outlet gate) | `layout/AppShell.tsx` | `crossApp.test.tsx` |
| 20 | Tenant/workspace scope: switch purges cache, aborts requests, clears state | PRESERVED (PR #28 addition kept) | `SessionScope.reset` | `session.test.tsx`, `connection.test.tsx` |
| 21 | SSE reconnect with `Last-Event-ID`, no new snapshot; stops on 401 | PRESERVED (SSE is PR #28 only) | `sse/runStream.ts`, `sse/useRunStream.ts` | `sse/sse.test.ts` |

Code changes: `api/client.ts` (readCsrfToken), `api/hooks.ts` (useApiMutation 401). Tests: `session/regression.test.tsx`.
Reverting rows 8 and 14 makes two tests fail (verified by stashing the source changes).
