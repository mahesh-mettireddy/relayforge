# Round A, Reviewer A: architecture and design invariants

Reviewer identity: fresh-context sub-agent of the Kiro orchestrator. No session ID is exposed to this agent, so none is recorded.
Reviewed commit: `cb19867ec4a2b8a172ad7dcef3ddd09af37d01ff`, branch `feat/operational-readiness`. Base `7ef4090` is an ancestor of this commit.
Scope: `docs/ADR.md`, `HLD.md`, `LLD.md`, `SECURITY.md`; `backend/src/relayforge` (domain, policy evaluator, approval, application ports, api/auth); `reasoning-worker/src/auth.ts`. No implementation file was modified.

Severity scale: Blocker, Major, Minor, Info.

## Summary

Default-deny, rule precedence, approval binding and tenant checks in the domain layer behave as specified. The weak points are in what is not yet enforced or implemented. The budget ledger port cannot meet its documented idempotency requirement. The dependency-vector builder does not require the model, prompt, policy or capability entries that the invalidation design relies on. The MCP egress control and the token estimator do not exist in code yet, so those two questions cannot be confirmed from source. The gateway replay cache is safe against replay but has a head-of-line expiry flaw and an undocumented per-replica scope.

Test execution: `pytest` collection fails in this sandbox because `hypothesis` could not be installed (`ModuleNotFoundError`, `pip install` had no effect). The Python unit suites were therefore not run, and nothing below claims a passing run. The replay-cache reproduction used plain Node and the algorithm copied from `auth.ts`.

## Findings

### A-01 Gateway replay cache: expired ids stay behind a longer-lived head entry (Minor, confirmed)

Requirement: SEC-91 (`SECURITY.md:326`), comment contract in `reasoning-worker/src/auth.ts:45-49`.
Evidence: `auth.ts:56-59` sweeps expired entries from the front of the insertion-ordered Map and stops at the first unexpired one (`else break`). The comment on line 58 assumes insertion order follows expiry. It does not. The Python issuer accepts any lifetime from 1 to 60 s (`backend/src/relayforge/infrastructure/service_tokens.py:15,40`) and the gateway accepts any `exp - iat` up to 60 (`auth.ts:97`). One 60 s token at the head therefore pins every later short-lived entry until it expires.
Reproduction (algorithm copied verbatim, capacity 10 000): insert one 60 s token, then 9 999 one-second tokens; at t+5 all short tokens are expired, yet `accept("fresh-1", ...)` returns `false` and `size` stays 10 000. At t+61 it returns `true`.
Impact: availability only. The failure direction is safe, since an unexpired id is never dropped. A valid token is refused with reason `REPLAY` (401) when the cache is full of already-expired ids, which also misreports the cause. At the 10 000 capacity this needs about 167 tokens per second, so it is unlikely at current scale. No caller of `issue_service_token` exists yet (grep of `backend`), so the real issuance pattern is unknown.
Correction: when `size >= capacity`, run a full sweep before refusing, or keep a min-heap on `exp`. Return 503 or a distinct reason for "cache full" instead of `REPLAY`. Either issue fixed lifetimes (60 s) or drop the ordering assumption from the comment.
Test to add: in `reasoning-worker/test/auth.test.ts`, a mixed-lifetime case like the reproduction above. The existing test at line 85 only covers uniform lifetimes.
Verification status: reproduced by script; no repository test covers it.

### A-02 Replay protection is per process and per replica, and the architecture documents do not say so (Minor, confirmed)

Requirement: SEC-91, TB3 (`SECURITY.md:89`), INV-11.
Evidence: `ReplayCache` is a process-local Map created once in `server.ts:51`. The code comment (`auth.ts:47-48`) states a token can be replayed once per replica, and the test at `auth.test.ts:77` names the scope as per process. `SECURITY.md` SEC-91 and TB3 mention neither replay protection nor its scope, and ADR-20/HLD do not state the gateway replica count. A restart also empties the cache, so a token captured within 60 s can be reused after a gateway restart.
Impact: bounded by the 60 s lifetime, the 5 s clock skew allowance (`auth.ts:7,98`) and the fixed operation claim (`proposals:generate`). The token carries no request-body binding, so a replayed token authorizes any envelope within its lifetime.
Correction: state in SEC-91 that replay detection is best effort and per process, and state the single-replica assumption in DEPLOYMENT/HLD. If multiple gateway replicas are planned, either bind the token to a body hash (`ath`-style claim) or move `jti` tracking to shared storage.
Verification status: confirmed by reading code and docs; no multi-replica test exists.

### A-03 Budget ledger port has no reservation key, so replayed activities double-reserve (Major, confirmed)

Requirement: `AGENT_HARNESS.md:178` ("Keyed by (run, reservation key). Replay returns the existing reservation") and `:381`; LLD DSP-13 (`LLD.md:457`); INV-17.
Evidence: `application/ports/transactional.py:69-71` defines `reserve(uow, run_id, kind, amount) -> bool` and `settle(uow, run_id, kind, actual)`. Neither takes a reservation key or call ID. DSP-13 implements the reservation as `UPDATE run_budgets SET reserved = reserved + $n ...`, and `migrations/sql/0001_tables.sql:442-457` (`run_budgets`) has only aggregate `reserved`, with no per-reservation row or unique key. `model_calls` records `reserved_tokens` (line 468) but is written after the call and is not tied to the `reserve` step.
Failure modes: (1) Temporal retries `reserve_budget` after a timeout; the second execution adds the amount again. This inflates `reserved` until the run is refused budget it never used. (2) A worker crash between `reserve` and `settle` leaves `reserved` permanently raised: there is no lease, no sweeper and no link from `settle` back to the specific reservation. (3) `settle` receives only `actual`, so it cannot subtract the correct reserved amount.
Correction: add a `budget_reservations` table keyed by `(tenant_id, run_id, reservation_key)` holding kind, amount and state (`RESERVED`, `SETTLED`, `RELEASED`), with the counter update and the row insert in one transaction (`INSERT ... ON CONFLICT DO NOTHING`, update the counter only when a row was inserted). Change the port to `reserve(uow, run_id, key, kind, amount)` and `settle(uow, key, actual)`. Add a recovery rule that settles unknown-usage reservations at the ceiling, as `AGENT_HARNESS.md:372` requires.
Test to add: call `reserve` twice with the same key and assert `reserved` rises once; kill between reserve and settle and assert recovery.
Verification status: confirmed by reading; no implementation of the port exists to run.

### A-04 Dependency vector does not require policy, model, prompt or capability entries (Major, confirmed for the domain code)

Requirement: INV-06, INV-10, INV-15; LLD REC-08 (`LLD.md:500`); DATA-HSH-02 (`DATA_MODEL.md:927`); DATA-T20 (`DATA_MODEL.md:376-385`, also `0001_tables.sql:294-301`).
Evidence: `domain/hashing.py:184-197` `dependency_vector_hash(entries, revocation_epoch)` accepts any list of `DependencyEntry` with any free-text `dep_type`, including an empty list. `ActionHashDocument` (`hashing.py:118-170`) binds `capability_version` and connector and contract revisions but not policy version, model profile or prompt revision. Approval binding to those therefore depends entirely on the caller putting `POLICY`, `MODEL_PROFILE`, `PROMPT` and `CAPABILITY` entries in the vector. Nothing in the domain or the ports enforces that, and `Approval.request` (`approval.py:77-93`) only checks that the hash is 32 bytes.
Failure scenario: a caller builds an approval vector from the entity revisions only. A policy revision, prompt revision or model profile change bumps `dependency_versions`, but `effective_status` (`approval.py:95-107`) compares equal hashes and reports APPROVED. The same applies to a context envelope built without `MODEL_PROFILE`.
Secondary gap: `model_calls` (`0001_tables.sql:458-475`) records `model_profile_id` and `dependency_vector_hash` but no model or prompt revision number, so an audit cannot say which prompt revision produced a proposal without the vector contents. Possible, depends on whether `context_envelopes.dependency_vector` (line 398) is joined; not verified.
Correction: add a builder in the domain that takes typed required kinds per purpose (approval: POLICY, CAPABILITY, CONNECTOR, CONTRACT, RUN_CAPABILITY; envelope: also MODEL_PROFILE, PROMPT, PRIVACY, MEMBERSHIP, GRANT) and rejects a missing kind and an unknown `dep_type`. Reject duplicate `(dep_type, dep_id)` pairs. Add property tests that changing any one revision changes the hash.
Verification status: confirmed by reading; the in-flight discard path (REC-08) is not implemented in `src`, so end-to-end invalidation is untested.

### A-05 MCP network protection cannot be confirmed; the design must not rely on private HTTP client internals (Major as a design risk, not confirmable in code)

Requirement: SEC-81, SEC-82, THR-13, THR-14, THR-16 (`SECURITY.md:127-130,436`); ADR-07 (`TRD.md:24`).
Evidence: `backend/src/relayforge/forge/mcp/__init__.py` is a one-line stub. SPK-05 is "not run" (`TRD.md:324-326`, needs Docker). The only MCP code is the spike server and `examples/financial-reconciliation/mcp_server`, which are servers, not the client-side egress control. Nothing in the repository applies a private-address policy to the MCP client.
Risk: the official MCP Python SDK builds its own HTTP client for streamable HTTP. A control that reaches into that client's private attributes (for example swapping its transport after construction) breaks silently on an SDK upgrade, and the SDK major version is only pinned later by SPK-05. SEC-81 and THR-14 require validating the IP actually connected to, including every redirect hop, which a pre-check on the URL does not provide.
Correction: enforce egress in two layers. First, network level: the connector worker may reach only an egress proxy or an allowlisted subnet (the compose check at `deploy/compose/check_config.py:26` does this for model egress only; add the equivalent for connectors). Second, application level through a public extension point: pass a custom `httpx` client factory or transport that resolves the name, rejects non-global addresses and connects to the validated IP, if the pinned SDK version exposes such a parameter (to verify against the pinned version). Add a startup self-test that fails closed if the hook is not applied, and an SDK-upgrade test that asserts a private address is refused.
Verification status: not verifiable. Marking this requirement UNVERIFIED rather than satisfied is correct until SPK-05 produces evidence.

### A-06 Token estimation has no implementation or measured error bound (Major for a budget safety claim, confirmed gap)

Requirement: CTX-14, CTX-32; `CONTEXT_ENGINE.md:139,476-477`; `AGENT_HARNESS.md:366-367`.
Evidence: grep of `backend/src` finds no estimator. `CONTEXT_ENGINE.md:476-477` states the estimator for providers without a tokenizer "is not specified" and defers to SPK-07, and the 5 percent safety margin is called "a proposal" (line 139). The reservation in DSP-13 is "estimated input plus maximum output", so a systematic under-estimate lets real usage exceed the reservation. The schema accepts this (`run_budgets` has no CHECK on `reserved + consumed`, `overrun` is generated), which means overrun is recorded but not prevented.
Correction: pin one estimator per model profile with a stated direction of error (round up). Reserve with the margin applied to the input estimate, not only to the context limit. Record estimate versus actual in `model_calls` and alert when actual exceeds estimate by more than the margin. Treat a missing estimator as `CONTEXT_BUDGET_EXCEEDED`, not a zero estimate.
Verification status: gap confirmed; no code to test.

### A-07 Policy evaluator default-deny and approval binding (Info, confirmed correct, with two caller-side dependencies)

Evidence: `domain/policy/evaluator.py:92-108` returns DENY with `DEFAULT_DENY` when no ALLOW or APPROVAL rule matches. Structural denies (missing identity, tenant mismatch, unknown data class, no grant, write in shadow or dry-run) apply before any rule, and a hard-deny rule beats approval and allow. `PolicyRule.__post_init__` (`model.py:54-63`) blocks wildcard ALLOW and APPROVAL rules. `PolicyInput` has no free-text field, which keeps model output out of decisions.
Approval binding: `Approval.consume` (`approval.py:168-189`) checks tenant, CAS revision, APPROVED status, one-time use, action hash, logical action ID, expiry and dependency hash. `decide` blocks self-approval and a hash mismatch (`approval.py:130-133`).
Caller-side dependencies that no code enforces yet: (1) the evaluator returns `APPROVAL_REQUIRED` without knowing whether a valid approval exists, so dispatch must always call `consume` or `can_reuse_for_retry`; (2) `decide` does not check that the reviewer holds the approve permission (STM-P-02 requires it), so the API layer must do so. `can_reuse_for_retry` (`approval.py:191-205`) takes no `TenantContext`, unlike every other mutating method; tenant isolation there rests on the repository query.
Verification status: Python unit suites (`tests/unit/policy`, `tests/unit/domain`) could not be collected here (missing `hypothesis`), so results are from reading only.

### A-08 api/auth observations (Minor)

Evidence: `api/auth/router.py:127` calls the private `auth._exchange`, so the router bypasses the public surface of `Authenticator`; low risk but it blocks later refactoring. `login_state.unseal` (`login_state.py:25-38`) is stateless: the sealed login cookie stays valid for 600 s and is not marked used, so a replayed callback is stopped only by the identity provider rejecting a reused authorization code. State, nonce and PKCE verifier checks are otherwise present. `logout` and `rotate` under bearer auth pass `None` for the session cookie (`router.py:140-148`); behaviour of `sessions.revoke(None)` was not traced (possible, check `sessions.py`).
Correction: expose `exchange` publicly; add a test that a replayed callback with a reused code is refused; trace `revoke(None)`.

## Verdict

**Verdict**: NEEDS_CHANGES. No Blocker, but A-03 (budget reservations are not idempotent or recoverable), A-04 (dependency vector does not enforce required kinds) and A-05/A-06 (MCP egress control and token estimator absent, so unverified) should be resolved or explicitly accepted as deferred before the operational-readiness gate.
