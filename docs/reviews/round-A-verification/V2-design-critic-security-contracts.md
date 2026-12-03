# Round A verification, reviewer V2: Design Critic, security, privacy, tenant isolation and adversarial failure

| Field | Value |
|---|---|
| Reviewer | V2 |
| Persona | Design Critic Goldfish (`tools/egm-up/agents/design_critic.md`) |
| Mode | REVIEW (verification of prior findings plus new findings) |
| Standard | `tools/egm-up/resources/document_standards/feature-spec-standard.md` (Alternatives Rule, Risks & Limits, Proposed Architecture) |
| Upstream EGM revision | a05c9c7c53e92188ba2c10f8f63a59eab19a2572 |
| Reviewed commit SHA | d5e55d56f1ef9c8c295530b373ab052f5860cf9b (`git -C wt/review-round-a rev-parse HEAD`) |
| Independence mechanism | Fresh-context Kiro reviewer subagent. No author conversation. Persona, shared rules and standard read first. Other review reports, CORRECTIONS-* files and author narratives not read. |
| Perspective | Security, privacy, tenant isolation (RLS under pooling, grants, relay role), state ownership Temporal vs PostgreSQL, approvals bound to action hash, idempotency, adversarial failure modes |

## Scoped input files

Targets: `docs/LLD.md` (760 lines), `docs/DATA_MODEL.md` (1093), `docs/API_CONTRACTS.md` (787), `docs/SECURITY.md` (533).
Baseline: `docs/handoff/RelayForge_Kiro_Handoff.md` (H; consulted only through the A2 citations), `docs/README.md` (ID map; consulted only through citations).
Prior findings: `docs/reviews/round-A/A2-design-critic-contracts.md` (37 findings), `docs/reviews/round-A/RESOLUTION.md` (D-A01 to D-A23).
Executable cross-check, existence of a matching test only, no code review: `backend/migrations/sql/0003_rls.sql`, `backend/migrations/versions/0003_rls_roles_grants.py`, `backend/migrations/sql/0001_tables.sql`, `0002_integrity.sql`, `tests/security/**`, `tests/reliability/relay/**`, `tests/reliability/run/**`.
Test execution: not performed. `tests/security/conftest.py` needs `psycopg` and `RELAYFORGE_TEST_ADMIN_DSN`; neither exists in this sandbox (`ModuleNotFoundError: psycopg`). Every statement below that a test "exists" means the source file contains a matching test. It does not mean the test passed.

## Severity counts

| Class | Count |
|---|---|
| A2 findings verified | 37: RESOLVED 29, PARTIALLY_RESOLVED 6, NOT_RESOLVED 2, CONTESTED_BY_DECISION 0 |
| Blocker (open) | 0 |
| Major (open) | 4: A2-08 residual, A2-12 residual, V2-N01, V2-N02 |
| Nit (open) | 17: 6 A2 residuals (A2-17, A2-18, A2-20, A2-28, A2-30, A2-36) and 11 new (V2-N03 to V2-N13) |

## Verdict: FAIL

No Blocker remains. Four Majors are open, so the PASS condition is not met. Two are carried over from A2 (A2-08 and A2-12 are only partly corrected). Two are new (V2-N01 approval status writable without the checker, V2-N02 approved arguments not frozen or re-hashed at dispatch).

## A2-01 closure statement

A2-01 (relay cross-tenant read) is closed by the documents and a matching executable test exists in source. The grant itself is closed. The proof of closure is not complete, because this reviewer could not run the tests.

Document evidence:
- `DATA_MODEL.md:950` (DATA-RLS-04) limits `rf_relay` to a `USING (true)` SELECT and UPDATE policy on `outbox` with column grants. It names the `relay_command_status` view and states that `rf_relay` has no SELECT on `runs`, `approvals`, `action_proposals`, `action_intents`, `resource_reservations`, `activations` or any other business table.
- `DATA_MODEL.md:955` (DATA-RLS-09), `:983` to `:987` (grant matrix), `:1054` (alternatives), `LLD.md:434` (OBX-13), `SECURITY.md:328` (SEC-95) and D-A17 agree on this.
- The A2-01 acceptance text asked for exactly one `USING (true)` table. The documents now allow two (`outbox` for `rf_relay`, `reconcile_queue` for `rf_worker`, `DATA_MODEL.md:950`, `:626`). The reason is D-A02, which moved the reconciler into Temporal activities. Neither table holds business data. I accept this deviation. V2-N04 asks for the wording to be made exact, because a third cross-tenant read exists in the view.

Executable evidence that exists (not executed by me):
- `backend/migrations/sql/0003_rls.sql:68-70` creates exactly the three policies documented. `0003_rls_roles_grants.py:96-103` grants `rf_relay` column-limited SELECT on `commands`, `reconciliations` and `outbox`, and SELECT on the view.
- `tests/security/test_relay_isolation.py:18-136` has 13 tests. They cover no privilege on other tables, `SELECT goal FROM runs` and `SELECT arguments FROM action_proposals` failing with `InsufficientPrivilege`, cross-tenant visibility of `outbox` limited to granted columns, tenant-scoped column-limited `commands` access, the view exposing only IDs and state, and the relay moving a command only from PERSISTED to DELIVERED.
- `tests/security/test_catalog_and_grants.py:91-100` asserts the exact set of `USING (true)` policies (`outbox` SELECT and UPDATE for `rf_relay`, `reconcile_queue` SELECT for `rf_worker`).
- `tests/security/test_tenant_isolation.py:73` (cross-tenant discovery only where documented) and `tests/reliability/relay/test_relay_delivery.py:260` (relay connection cannot read business tables).

What is missing for full closure: a recorded passing CI run of `ci-security.yml` (and `ci-integration.yml`, which sets `RELAYFORGE_TEST_ADMIN_DSN` at lines 202, 273, 337) at commit d5e55d5. Closure of A2 as a whole also needs the owner to record this independent review, and A2-08 and A2-12 are still open.

## Per-finding verification of A2-01 to A2-37

Status values: RESOLVED, PARTIALLY_RESOLVED, NOT_RESOLVED, CONTESTED_BY_DECISION. "Test" gives the matching executable test in source when one exists (not executed).

| A2 ID | Sev (A2) | Status | Evidence (file:line) | Residual or note |
|---|---|---|---|---|
| A2-01 | Blocker | RESOLVED | DATA_MODEL.md:950, 955, 983-987, 1054; LLD.md:434; SECURITY.md:328; 0003_rls.sql:68-70 | See closure statement. Test: test_relay_isolation.py, test_catalog_and_grants.py:91. |
| A2-02 | Major | RESOLVED | LLD.md:425 (OBX-04 REJECT_DUPLICATE plus USE_EXISTING, closed run workflow never restarted), :498 (REC-06 b uses `recon:` workflow), :722 (open issue 11 closed) | Different mechanism from A2-02's proposal (ALLOW_DUPLICATE). Consistent with D-A18 and internally coherent. Test: test_relay_delivery.py:193, test_relay_reconciliation.py:109-148. |
| A2-03 | Major | RESOLVED | LLD.md:393 (signal is wake-up only), :394 (apply activity reads `commands`, DEFER while claimed/DISPATCHING), :395 (no apply between DSP-03 and DSP-08, status change waits), :518 (REC-W-10); DATA_MODEL.md:459 | Single copy of pending commands. Test: test_run_workflow.py:374. |
| A2-04 | Major | RESOLVED | LLD.md:423 (no head-of-line rule), :429 (alerting row never blocks), :430 (OBX-09) | Test: test_relay_delivery.py:216. |
| A2-05 | Major | RESOLVED | DATA_MODEL.md:428-435 and :939 (control_revision separate from last_event_sequence), LLD.md:23, :356, API_CONTRACTS.md:28, :183 | API naming residual in V2-N10. |
| A2-06 | Major | RESOLVED | DATA_MODEL.md:436-437 (`pause_requested`, `cancel_requested_at`), :499 (`run_capability_revocations`), :459; LLD.md:123 (STM-R-24 cancel guard), :447 (DSP-03 reads both and the revocation table) | Run schema does not expose the new fields (V2-N10). Clearable intent is V2-N03. Test: test_run_workflow.py:414, test_domain_run_machine.py:121. |
| A2-07 | Major | RESOLVED | DATA_MODEL.md:441-446 (counters), :460 (`run_clarifications`), :472 (`transition_keys`), :481 (`context_envelopes`), :91 (DATA-GEN-15) | LLD.md:358 still decrements `pending_command_count` (V2-N11). |
| A2-08 | Major | PARTIALLY_RESOLVED | Fixed in DATA_MODEL.md:872 (`tenant_events`), :941 (DATA-CAS-06). Not fixed in LLD.md:303 (STM-H-01 still `EV(connector.health_changed)`), LLD.md:331 (STM-V-01 still `EV(activation.changed)`), LLD.md:13 (EV defined as a `run_events` insert). API_CONTRACTS.md has no `GET /v1/events` although DATA_MODEL.md:872 cites API-094. API-S-02 (API_CONTRACTS.md:342) still lists the tenant events in the per-run stream. | Open Major. The failure scenario survives in the LLD text: an implementer following STM-H-01 writes a run event that needs a run. The new tenant stream has no endpoint, permission or authorization rule, which is a tenant-isolation gap for SSE (SEC-16). See V2-R08. |
| A2-09 | Major | RESOLVED | LLD.md:109-112 (STM-R-10b and STM-R-11b) | Test: test_domain_run_machine.py (property tests). |
| A2-10 | Major | RESOLVED | DATA_MODEL.md:703-714 (acquire from RELEASED only, predicate names the full STM-G-04 set), LLD.md:454 (DSP-10), :456 (DSP-12), :447 (DSP-03 step 2) | Release path after a definitive failure is not stated (V2-N07). Test: test_domain_action_approval.py:284, test_integrity_triggers.py:218. No PostgreSQL concurrency test for the acquire predicate located. |
| A2-11 | Major | RESOLVED | DATA_MODEL.md:535-550 (no table CHECK, `overrun`, `is_overrun`), LLD.md:457 (DSP-13) | Test: test_integrity_triggers.py:410. |
| A2-12 | Major | PARTIALLY_RESOLVED | Fixed: `Executed by` column in LLD tables (LLD.md:98, :232-241, :289-297), admission inserts QUEUED (LLD.md:101), reconciler moved to `rf_worker` (DATA_MODEL.md:961), `tenants` UPDATE granted to both roles (DATA_MODEL.md:938). Not fixed: DATA_MODEL.md:989 gives `rf_worker` S, I, U on all `approvals` columns although STM-P-02, -03 and -05 are `rf_api` only (LLD.md:233, :234, :236). The per-transition role test promised at DATA_MODEL.md:964 expects every other role to get a permission error, which cannot hold for these rows. No test with that behavior exists (grep for per-transition role tests in tests/ returned nothing). | Open Major. See V2-N01. |
| A2-13 | Major | RESOLVED | DATA_MODEL.md:953 (DATA-RLS-07 role `rf_grader`, RESTRICTIVE `no_holdout` policy), :955, :1054; 0003_rls.sql:73-74 | Test: test_tenant_isolation.py:200 (holdout hidden even if a setting is changed), :214. |
| A2-14 | Major | RESOLVED | API_CONTRACTS.md:679-715 (PORT-26 `UnitOfWork`, PORT-27 `DispatchClaimStore`, PORT-28 to PORT-33), :612 (AuditSink joins the UoW) | `OutboxRelayStore` methods take no UoW (V2-N13). |
| A2-15 | Major | RESOLVED | API_CONTRACTS.md:645-646, :670-673 (`Verifier` service, `verification_capability_id`, `verification_guarantee`); DATA_MODEL.md:306-317 (CHECKs forbid self-verification and a missing verifier on WRITE); LLD.md:452 (DSP-08) | `verification_capability_id: CapabilityId | None` in the port type contradicts the DATA CHECK for WRITE (nit in V2-N13). Test: test_integrity_triggers.py:178, :200. |
| A2-16 | Major | RESOLVED | DATA_MODEL.md:270-273 (`read_secret_ref`, `write_secret_ref`), :305-309 (`credential_class`); LLD.md:27 (STM-G-06), :293 (STM-C-05 write probe); SECURITY.md SEC-94; API_CONTRACTS.md:705 (PORT-35) | No located test asserts that a shadow run resolves only `read_secret_ref` (T16 resolver audit). Schema CHECKs are tested (test_integrity_triggers.py:457). |
| A2-17 | Major | PARTIALLY_RESOLVED | Fixed: LLD.md:446 (DSP-02b), DATA_MODEL.md:937 (entities written only by `rf_worker`), `freshness` in the descriptor (API_CONTRACTS.md:647). Not fixed: LLD.md:628-636 (section 14.5) still shows the API performing "verified update of E" and returning 409 with the approval REVOKED. | Residual is a Nit (diagram contradicts DATA-CAS-02). See V2-N12 for the unstated check-to-send window. |
| A2-18 | Major | PARTIALLY_RESOLVED | Fixed: LLD.md:120 (STM-R-21 requires `resolution_basis = VERIFIED`), :122 (STM-R-23), :495 (REC-03), DATA_MODEL.md:610-625 (nullable basis, self-attestation trigger), API_CONTRACTS.md ERR-114. Not fixed: DATA_MODEL.md:610 cites "LLD section 3.3 (STM-Q)". LLD has no section 3.3 and no STM-Q rows (grep). `VERIFY_NOW` appears in DATA and API only (API_CONTRACTS.md:214, DATA_MODEL.md:613), not in LLD. | Residual Nit: define the reconciliation request lifecycle or remove the dangling reference. Test: test_integrity_triggers.py:285, :299. |
| A2-19 | Major | RESOLVED | API_CONTRACTS.md:246 (API-016 revoke), :147 (`connector:revoke`); LLD.md:293 (STM-C-05 final step of validation), :297 (STM-C-09 `rf_api`) | |
| A2-20 | Major | PARTIALLY_RESOLVED | Tier columns on DATA tables (DATA_MODEL.md:97 onward and each requirement table), API rows (last column), SECURITY rows. N-1 and previous-release gates moved to P1 (DATA_MODEL.md:1041, LLD.md:515). LLD STM, DSP, REC and OBX tables have no Tier column (grep "tier" in LLD.md matches nothing). | Residual Nit. A2-20 listed STM rows. RESOLUTION.md D-A15 names FRD/SRD/DATA/API only, so this is an unrecorded narrowing. Outside my security focus. |
| A2-21 | Major | RESOLVED | LLD.md:737, DATA_MODEL.md:1047, API_CONTRACTS.md:764 (each lists chosen option, alternative and trade-off) | Rejection reasons are technical. No unsupported attribution found. |
| A2-22 | Nit | RESOLVED | LLD.md:383 | |
| A2-23 | Nit | RESOLVED | API_CONTRACTS.md:128-134 | |
| A2-24 | Nit | RESOLVED | DATA_MODEL.md:523, :622, :655, :686, :731 (run-scoped composite keys) | Test: test_integrity_triggers.py:560. |
| A2-25 | Nit | RESOLVED | LLD.md:448 (DSP-04 global), DATA_MODEL.md:936 | |
| A2-26 | Nit | RESOLVED | DATA_MODEL.md:1012 (delete trigger keyed on `current_user = 'rf_admin'` and `app.retention_job_id`, no DDL) | |
| A2-27 | Nit | RESOLVED | DATA_MODEL.md:232-246, :433 (`submission_key` authoritative), API_CONTRACTS.md:27 | Test: test_integrity_triggers.py:326, :343. |
| A2-28 | Nit | PARTIALLY_RESOLVED | Read side fixed: API_CONTRACTS.md:205, :288 (`effective_status` computed, no write on read). Decision side not stated: LLD.md:235 and :238 still say "lazily at read or decision time" and assign STM-P-04 and STM-P-07 to `rf_worker`; the API decision path (LLD.md:636) returns 409 with the approval REVOKED and does not say the revocation commits separately. | Residual Nit. Test: test_approval_store_pg.py:293 shows the expired state is persisted in code. |
| A2-29 | Nit | RESOLVED | LLD.md:608-609 | |
| A2-30 | Nit | NOT_RESOLVED | LLD.md:294-296 (connector ACTIVE still stored and rewritten by `rf_worker` transitions), :730 (open issue 10 unchanged). No sweep job in REC-06 (LLD.md:498) covers STM-C-08 or STM-V-04 activation expiry. | Nit. An expired activation leaves the connector displayed as ACTIVE until a job that does not exist runs. |
| A2-31 | Nit | RESOLVED | DATA_MODEL.md:882 (`security_audit_events`), :662-666 (no FK from intents to audit) | Test: test_catalog_and_grants.py:237. |
| A2-32 | Nit | RESOLVED | DATA_MODEL.md:525, :733 (GIN indexes), :854, :866, :877, :886 (trace_id CHECKs) | |
| A2-33 | Nit | RESOLVED | DATA_MODEL.md:949 (DATA-RLS-03: repositories refuse autocommit, checkout hook, test). The policy-raises-error option was declined with a reason (identity-lookup policies run before a tenant is known). | RESOLUTION.md records no decision for this deviation; the substantive risk is closed. Test: test_tenant_isolation.py:274, :295; test_approval_store_pg.py:450. |
| A2-34 | Nit | RESOLVED | API_CONTRACTS.md:675 (descriptor authoritative) | |
| A2-35 | Nit | RESOLVED | LLD.md:241 (STM-P-10 CONSUMED to EXPIRED) | |
| A2-36 | Nit | NOT_RESOLVED | API_CONTRACTS.md:753 (open issue 4) still opens with "The task asks for..."; API-G-03 at :362 states the payload-only rule | The cited "task" is not in the baseline. The AGENT_HARNESS.md side is out of scope here. |
| A2-37 | Nit | RESOLVED | API_CONTRACTS.md:707-715 (PORT-36 to PORT-38) | |

## New findings

### Major

#### V2-N01 Approval status is writable by `rf_worker` and `rf_api` without any database proof of a checker decision

- **Severity:** Major. **Section:** DATA_MODEL.md DATA-T38 (:719-735), grant matrix (:989), DATA-IMM-01 (:1012), DATA-ROL-04 (:964), DATA-ROL-05 (:965); LLD.md STM-G-01 (:22), STM-P-02, -03, -05 (:233, :234, :236), STM-X-08 (:374).
- **Standard clause failed:** Risks & Limits (security implication not mitigated). Also INV-09 and SEC-27, SEC-29 ("consumption and revocation MUST be atomic", "self-approval MUST be rejected").
- **Counterexample:**
  1. The matrix gives `rf_worker` S, I, U on every `approvals` column (`DATA_MODEL.md:989`). The worker is the process that runs the model loop, adapters and Presidio.
  2. A defect or a compromise in that process runs `UPDATE approvals SET status = 'APPROVED' WHERE id = $1` on a PENDING row. The only database barriers are the status enum CHECK, the `consumed_logical_action_id` CHECK and the unique index. `approval_decisions` has a no-self-approval CHECK (`:744`), but nothing ties `approvals.status` to a decision row. `approvals` is not in the DATA-IMM-01 trigger list (`:1012`).
  3. The action then passes STM-P-06 (`status APPROVED`, hash equal) and DSP-03 consumes the approval. The maker and checker rule is enforced only by application code in `rf_api`.
  4. `rf_api` holds `U (status, ...)` too (`:989`), so an API defect can do the same without a decision row.
  5. The test planned at `DATA_MODEL.md:964` ("execute the transition as each other service role and expect a permission error") fails for these rows by construction, and the test file does not exist. `tests/security/expectations.py:105-106` mirrors the matrix, so the grant manifest test would pass and hide the gap.
- **Proposed edit:** Add to DATA-T38 a `BEFORE UPDATE` trigger on `approvals` with these rules. (a) `PENDING` to `APPROVED` or `REJECTED` only when `current_user = 'rf_api'` and a row exists in `approval_decisions` in the same Tx with `decision` matching, `actor_principal_id <> maker_principal_id`, `bound_action_hash = action_hash` and `expected_approval_revision = OLD.revision`. (b) `rf_worker` may only write `APPROVED` to `CONSUMED` (with `consumed_logical_action_id = action_id`), `PENDING` or `APPROVED` to `EXPIRED`, and `PENDING`, `APPROVED` or `CONSUMED` to `REVOKED` with `reason_code`. (c) Every other transition raises. Narrow `rf_worker` to `U (status, reason_code, consumed_logical_action_id, consumed_at, revision, updated_at)`. Add `approvals` to the DATA-IMM-01 column-restricted list so `action_hash`, `bound_resources`, `maker_principal_id`, `scope`, `expires_at` and `dependency_vector*` never change after insert.
- **Acceptance test:** As `rf_worker`, `UPDATE approvals SET status = 'APPROVED'` on a PENDING row raises. As `rf_api`, the same update without a matching APPROVE decision row raises, and with a decision whose actor equals the maker raises. As `rf_worker`, `UPDATE approvals SET action_hash = ...` raises. The DATA-ROL-04 transition-role test exists and passes for every `Executed by` row of LLD section 4.1.

#### V2-N02 Approved arguments and canonical hash are not frozen, and dispatch compares stored hashes without recomputing

- **Severity:** Major. **Section:** DATA_MODEL.md DATA-T33 (`action_proposals` is `[MUT]`, :638-660), DATA-IMM-01 (:1012), grant matrix "Actions" row (:988); LLD.md STM-P-06 (:237), STM-X-02 (:368), DSP-03 (:447), DSP-06; SECURITY.md SEC-30 (:237), THR-06 (:120).
- **Standard clause failed:** Risks & Limits. Approval binding (INV-09, INV-10) is stated in SECURITY but not carried into the dispatch protocol.
- **Counterexample:**
  1. A reviewer approves action X, `arguments.amount = 50000`, `canonical_hash = H1`. The approval stores `action_hash = H1`.
  2. Before DSP-03, a defect or compromise of the worker (grant: S, I, U on `action_proposals`, `:988`) runs `UPDATE action_proposals SET arguments = jsonb_set(arguments, '{amount}', '5000000') WHERE id = X`. `canonical_hash` is untouched. `action_proposals` is not in the immutability list, and `arguments` is outside any column restriction.
  3. DSP-03 checks "hash equals the intent hash" (`LLD.md:237`). Both are stored values, still H1. The existing trigger checks that the intent hash equals the proposal hash (`test_integrity_triggers.py:150`), which compares two stored columns.
  4. The adapter request is built from `arguments` (DSP-06). The ticket is created for 5,000,000 under an approval for 50,000. SEC-30 says dispatch MUST recompute the hash. No LLD step does (grep "recompute" in LLD.md returns nothing).
  5. T09 as worded ("approve, then alter a material argument, then dispatch") is satisfied only if the test alters the domain object. The database-level alteration above is not covered (`test_approval_store_pg.py:200` compares two hashes in the store).
- **Proposed edit:** (a) Add a column-restricted immutability trigger for `action_proposals`: after the row leaves `PROPOSED`, `arguments`, `canonical_hash`, `hash_version`, `capability_id`, `resource_key`, `expected_resource_revision` and `idempotency_key` cannot change. (b) Add to DSP-03 step (1): "recompute the canonical hash from the stored `arguments`, `capability_id`, destination, `resource_key` and the refreshed bound resource revisions with `hash_version`, and require equality with the proposal, the intent and the approval". (c) State in DSP-06 that the adapter request is built only from the payload that was hashed in (b), with no second serialization.
- **Acceptance test:** As `rf_worker`, `UPDATE action_proposals SET arguments = ...` on an AUTHORIZED action raises. T09 variant using a superuser fixture to bypass the trigger: dispatch returns `APPROVAL_HASH_MISMATCH`, the action is DENIED, the adapter receives zero calls.

#### V2-R08 (carried from A2-08) Tenant event stream has no endpoint, permission or isolation test

This is the residual of A2-08, restated here because it is a tenant-isolation gap. `DATA_MODEL.md:872` serves `tenant_events` through `GET /v1/events` (API-094). API_CONTRACTS.md contains no API-094 and no `/v1/events`. SEC-13 requires every ID-bearing route including SSE to authorize explicitly, and SEC-16 requires periodic membership rechecks. Counted under A2-08, not as a separate finding. Fix: add API-094 with permission, tenant-scoped SSE rules (SEC-16), a T06 and T20 negative test, and change `EV(connector.health_changed)` and `EV(activation.changed)` in LLD.md:303 and :331 to a `TEV(...)` side effect that inserts a `tenant_events` row. Acceptance: with no run in the tenant, a probe failure commits and tenant B cannot read tenant A's events through an A session.

### Nit

- **V2-N03 Cancel and pause intents can be cleared.** `DATA_MODEL.md:978` lets `rf_api` UPDATE `cancel_requested_at` and `pause_requested`, and `rf_worker` UPDATE all other columns of `runs`. No trigger makes `cancel_requested_at` write-once. `DATA_MODEL.md:436-437` and the only CHECK at `DATA_MODEL.md:453` do not stop `UPDATE runs SET cancel_requested_at = NULL`. A clearing defect restores the A2-06 failure (cancel acknowledged with 202, writes resume). Edit: trigger that rejects any change of `cancel_requested_at` from non-null to null, and allows `pause_requested` to return to false only for `rf_worker` through STM-R-33. Test: `UPDATE runs SET cancel_requested_at = NULL` raises as every service role.
- **V2-N04 Cross-tenant read count is stated as two, but there are three paths.** `DATA_MODEL.md:950` says "two cross-tenant read policies exist in total". The `relay_command_status` view (`0003_rls.sql:77-78`, owned by `rf_admin`, `BYPASSRLS`, no tenant predicate) returns `tenant_id, run_id, command_id, state` for all tenants (`test_relay_isolation.py:47-52` asserts this). DATA-RLS-09 (`:955`) lists it as an exception, so the text is self-inconsistent rather than wrong. Also D-A17 and SEC-95 (`SECURITY.md:328`) say the relay reads `commands` only through the view, while `DATA_MODEL.md:983` and `0003_rls_roles_grants.py:96` also grant direct column SELECT on `commands` and `reconciliations` under the tenant policy. Edit: state "two policies and one view" in DATA-RLS-04 and rewrite SEC-95 to match the grant matrix, including `reconciliations`.
- **V2-N05 RLS limit is not stated.** DATA-RLS-07 (`:953`) rejects a GUC for holdout because any role can set it. The tenant GUC has the same property: code running as `rf_api`, `rf_worker` or `rf_relay` can call `set_config('app.tenant_id', <other tenant>, true)`. RLS therefore stops missing-predicate and cross-tenant-ID defects, not code execution inside a service role. SECURITY.md TB2 (`:89`) and THR-03, THR-04 do not say so. The worker also resolves every tenant's connector secrets. Edit: add the limit to SECURITY.md section 3 and TB2, so INV-18 is not read as isolation against a compromised service process.
- **V2-N06 Gateway token has no replay or request binding.** SEC-91 (`SECURITY.md:326`) specifies HS256, audience, 60 s expiry and an operation claim. It does not pin the algorithm list to HS256 only (`SEC-01` covers API tokens, not this one), has no `jti` single-use rule and no claim binding the envelope hash or tenant. A token observed on the internal network is replayable for 60 s with a different envelope. Edit: require `alg` pinned to HS256, a `jti` cache for the 60 s window, and `envelope_sha256` and `tenant_id` claims checked by the gateway. Test: replay with a modified body returns 401.
- **V2-N07 No release basis for a definitive failure.** After DEFINITIVE_FAILURE with no retry (STM-A-14, `LLD.md:198`; DSP-F09, `:475`) the reservation stays HELD. The allowed bases (`DATA_MODEL.md:703-714`) are KNOWN_NOT_SENT, VERIFIED_SUCCESS, VERIFIED_NO_EFFECT and AUTHORIZED_RESOLUTION. Release then depends on the lease sweep, which "decides: verify, release, or quarantine" and needs a lookup capability. Resource keys can stay blocked with `RESOURCE_CONFLICT`. Edit: STM-A-14 releases with basis `DEFINITIVE_FAILURE_NO_EFFECT` (add to the CHECK) when the capability contract classifies the failure as effect none.
- **V2-N08 Cancel can race COMPLETED against the CHECK.** `DATA_MODEL.md:453` (`CHECK (cancel_requested_at IS NULL OR status <> 'COMPLETED')`, also `0001_tables.sql:358`) rejects COMPLETED after a cancel was accepted, but STM-R-21 (`LLD.md:120`) has no `cancel_requested_at IS NULL` guard. A cancel accepted between the last verification and the transition makes the transition fail with a CHECK violation instead of a defined outcome. Edit: add the guard to STM-R-21 and send the run through STM-R-29. Test: cancel accepted at VERIFYING, expect CANCELLED, not an activity error.
- **V2-N09 "No business data" claims on cross-tenant tables are conventions.** `outbox.payload` (`DATA_MODEL.md:588-608`, size CHECK of 2048 bytes only) is readable cross-tenant by `rf_relay`, and `idempotency_keys.response_body` (`:232-246`) is classified INTERNAL while holding replayed responses. Nothing restricts the keys. Edit: per-`kind` key allowlist CHECK on `outbox.payload`, and a size CHECK plus "references and IDs only" rule on `response_body`. Test: inserting `{"goal": "..."}` as an outbox payload fails.
- **V2-N10 API `Run` schema does not match the revised data model.** `API_CONTRACTS.md:171-177` exposes `revision` (no such column on `runs`, `DATA_MODEL.md:428`), lacks `control_revision`, `cancel_requested_at` and the revoked capability list, while commands require `expected_control_revision` (`:183`). A client cannot learn the value it must send for REVISE_GOAL, REPLAN or ADJUST_BUDGET. API-042 (`:275`) says ETag is "run revision". Edit: rename to `control_revision`, add `cancel_requested_at` and `revoked_capability_ids`. Test: schema test compares OpenAPI `Run` with DATA-T24 columns.
- **V2-N11 Two writers and a phantom counter.** STM-D-03 (`LLD.md:358`) still lists `pending_command_count - 1` and `LLD.md:139` lists it as a run row field, while DATA-GEN-15 (`DATA_MODEL.md:91`) says it is a computed count. STM-R-25 and STM-R-27 (`LLD.md:126`, :128) set `pause_requested = true` at apply, but `DATA_MODEL.md:459` says `rf_api` sets it at acceptance. Edit: remove the counter decrement, and state that apply only confirms the flag.
- **V2-N12 Check-to-send window after DSP-02b is not stated.** DSP-02b (`LLD.md:446`) refreshes `SOURCE_CHECK` resources outside any Tx, then DSP-03 compares, then the call is sent later. The source can change between the refresh and the write for targets without conditional update (`external_fencing = NONE`). DSP-10 (`:454`) documents the outside-writer residual for fencing but not for approval freshness. Edit: state the window, and require `expected_resource_revision` as a target precondition when `external_fencing` is not NONE.
- **V2-N13 Port-level nits.** `OutboxRelayStore.claim_batch` and `acknowledge` (`API_CONTRACTS.md:693-695`) take no UnitOfWork although repositories "refuse to run outside a UnitOfWork" (`:679`), and the relay claim runs with no tenant set by design. State the exception. `verification_capability_id: CapabilityId | None` (`:645`) conflicts with the DATA CHECK (`DATA_MODEL.md:310`) that requires it for WRITE.

## Cross-check of document claims against executable tests

| Document claim | Matching test in source | Note |
|---|---|---|
| Relay has no read on business tables, exactly two `USING (true)` tables | test_relay_isolation.py, test_catalog_and_grants.py:91 | Present. Not executed by this reviewer. |
| Holdout hidden from `rf_api`, `rf_worker` even when a setting is set | test_tenant_isolation.py:200, :214 | Present. |
| Pooled connection does not retain tenant, autocommit refused | test_tenant_isolation.py:220-295, test_approval_store_pg.py:450 | Present. |
| Self-approval and self-attestation rejected | test_integrity_triggers.py:239, :285 | Present for decision rows and reconciliations. Does not cover the `approvals.status` write path (V2-N01). |
| Approval for hash A never authorizes hash B | test_approval_store_pg.py:200 | Compares stored hashes only (V2-N02). |
| Write capability cannot verify itself | test_integrity_triggers.py:178, :200 | Present. |
| Each LLD transition executes only as its named role (DATA-ROL-04) | none found | Not present and not satisfiable as written (V2-N01). |
| Shadow run resolves only `read_secret_ref` (A2-16, T16) | none found | Schema CHECKs only. |
| Failing outbox row never blocks a later cancel | test_relay_delivery.py:216, test_run_workflow.py:270 | Present. |

## Standard compliance (Alternatives, Risks & Limits)

Alternatives: LLD.md:737, DATA_MODEL.md:1047 and API_CONTRACTS.md:764 give each design choice a rejected option with a technical reason. They satisfy the Alternatives Rule for the choices A2-21 listed. SECURITY.md has no alternatives section for the HS256 token, the Squid proxy or Dex; ADR.md carries them and was not in scope.
Risks & Limits: the security limits are stated for audit tamper-resistance (SEC-64), Temporal without authentication in dev (SEC-92) and Compose isolation. The RLS limit and the post-refresh write window are not (V2-N05, V2-N12).
