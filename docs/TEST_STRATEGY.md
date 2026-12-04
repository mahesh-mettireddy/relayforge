# RelayForge test strategy

Source: H§14 (test strategy, T01..T28), with H§3 (layout, isolation), H§7, H§9, H§12, H§15, H§16 (hooks, reviewers), H§17 (traceability).
Handoff: [handoff/RelayForge_Kiro_Handoff.md](handoff/RelayForge_Kiro_Handoff.md). Document map and invariants INV-01..INV-20: [README.md](README.md).
This document owns the `TS` ID prefix and elaborates `T01..T28`. The T IDs and their oracles come from H§14. They are not renumbered or weakened here. Where a section below adds assertions, the added text only makes the H§14 oracle more exact.
Status: design specification. No test has been written or run. No result is claimed.

## 1. Requirements

Row format: `ID | Requirement | Source | Verification | Owner role`.

| ID | Requirement | Source | Verification | Owner role |
|---|---|---|---|---|
| TS-01 | The repository MUST have suites `tests/{unit,architecture,contract,integration,e2e,security,chaos,performance,fixtures}` and `evals/`. | H§3 | T01 | Architecture/contract lead |
| TS-02 | All test fixtures MUST live under `tests/fixtures` or `examples`. Examples are runnable consumers with a separate container and database, never a fallback runtime. | H§14 | T02 | Architecture/contract lead |
| TS-03 | Fakes MAY be injected through ports in test code only. Unit tests may mock ports explicitly. No fake backend success for a missing provider or connector. | H§3, H§14 | T01, T02 | Runtime/backend engineer |
| TS-04 | Test expectations MUST derive from approved requirements (RF, INV, H§ rules), not from observed implementation behaviour. | H§14, H§16 | Review record, T23 | Evaluation/QA/SRE reviewer |
| TS-05 | An author MUST NOT approve their own change or their own test oracle. Reviewers use a separate fresh context where supported. | H§14, H§16 | Review record | Evaluation/QA/SRE reviewer |
| TS-06 | Test failures MUST follow the failure protocol in section 5. | H§14 | Review record | Evaluation/QA/SRE reviewer |
| TS-07 | A test MUST NOT be weakened, skipped or altered merely to match a broken implementation. | H§14 | Review record, CI diff check | Evaluation/QA/SRE reviewer |
| TS-08 | Reports MUST distinguish passed, failed and skipped. A skip is never a pass. | H§14 | CI report | Evaluation/QA/SRE reviewer |
| TS-09 | Real provider tests MUST be skipped when no test key is configured, MUST be reported as skipped and MUST NOT count as pass. A live provider smoke or evaluation is an explicit release gate. | H§14 | T04 | Evaluation/QA/SRE reviewer |
| TS-10 | Ordinary deterministic CI MUST NOT require a paid API. | H§14 | CI config review | Evaluation/QA/SRE reviewer |
| TS-11 | CI MUST run formatting, lint and type checks, architecture constraints, migrations, unit, property, contract, integration and security tests, frontend build and Playwright, image scan, secret and dependency scan, and a clean-clone Compose smoke deployment. | H§14 | T26, T28 | Evaluation/QA/SRE reviewer |
| TS-12 | Integration tests MUST use Testcontainers or other disposable real dependencies, with independent expected outcomes and fault injection. | H§14 | T03, T05, T12 | Runtime/backend engineer |
| TS-13 | Every invariant INV-01..INV-20 MUST map to at least one automated test (section 4). | README | Traceability matrix | Evaluation/QA/SRE reviewer |
| TS-14 | Property-based tests (Hypothesis) MUST cover the catalogue in section 7. | H§14 | TS-PB01..PB08 | Runtime/backend engineer |
| TS-15 | Chaos cases MUST cover the catalogue in section 8. | H§14 | TS-CH01..CH10 | Runtime/backend engineer |
| TS-16 | Performance tests MUST be separate from functional tests and MUST report hardware, configuration and sample size. No fabricated metrics. | H§14, T24 | T24 | Evaluation/QA/SRE reviewer |
| TS-17 | TypeScript unit tests (Vitest) MUST cover the proposal gateway and UI transformation. Playwright tests MUST use the real API. | H§14 | T04, T20, T27 | Frontend/UX engineer |
| TS-18 | Dependencies and lockfiles MUST be pinned. `.env.example` holds placeholders only. Real keys are never committed. | H§14 | T28 | Connectors/security engineer |
| TS-19 | Test resources MUST be scoped. Dev, test and example environments use distinct credentials, database names and networks. | H§3, H§14 | T02, T06 | Connectors/security engineer |
| TS-20 | Each T test MUST store an evidence artifact (section 6). No "all tests green" claim without actual artifacts. | H§16 | T26 | Evaluation/QA/SRE reviewer |
| TS-21 | Independent reviewers MUST inspect critical changes and test oracles. | H§14 | Review record | Evaluation/QA/SRE reviewer |
| TS-22 | Production images MUST contain no tests, eval datasets, examples, fixtures or fake adapters. CI scans image contents. | H§3, T02 | T02 | Connectors/security engineer |
| TS-23 | Kiro hooks MUST trigger the relevant tests (section 11) and MUST NOT expose secrets or duplicate expensive tasks. | H§16 | Hook config review | Evaluation/QA/SRE reviewer |
| TS-24 | The CI gate table (section 10) MUST declare which suites run on PR, main and release. | H§14 | CI config review | Evaluation/QA/SRE reviewer |

## 2. Test pyramid and suite layout

```text
tests/
  unit/          pure domain and application logic, ports mocked explicitly, Vitest for TypeScript units
  architecture/  import-linter contracts, forbidden-import checks, production-image content checks
  contract/      port contract tests: every adapter and fake must satisfy the same behavioural contract
  integration/   real PostgreSQL, Temporal, example services via Testcontainers or disposable containers
  e2e/           Playwright browser flows against the real API and Compose stack
  security/      negative tests from the H§9 threat table (injection, tenant, SSRF, XSS, CSRF)
  chaos/         fault injection (section 8)
  performance/   load tests, kept apart from functional pass or fail (section 9)
  fixtures/      the only place for test data and fake adapters
evals/{datasets,graders,holdout,reports}/   evaluation assets, see EVALUATION_SPEC.md
```

Shape (widest to narrowest): many unit and property tests; contract and architecture tests per port; fewer integration tests with real dependencies; few e2e flows; security, chaos and performance suites that run at lower frequency. Sizes and counts are not fixed here. They are measured, not promised.

| Layer | Purpose | Real dependencies |
|---|---|---|
| unit | Domain invariants, transition tables, policy logic, canonical hashing, token budgeting | None. Ports mocked explicitly. |
| architecture | Dependency direction (T01) and image content (T02) | Source tree and built image. |
| contract | Behavioural substitutability of port implementations | Real disposable dependency for real adapters; fakes only in tests. |
| integration | Persistence, RLS, outbox, Temporal, adapters, Presidio, Pi gateway | PostgreSQL, Temporal, example DB, ticket service. |
| e2e | Browser journeys and reconnection | Full Compose stack. |
| security | Abuse cases per H§9 | Real stack, isolated test tenants. |
| chaos | Failure injection | Real stack with fault injection. |
| performance | Throughput and latency reporting | Documented hardware. |

## 3. Fixture isolation rules

1. Fixtures and fake adapters exist only under `tests/fixtures` and `examples` (TS-02).
2. Examples (`examples/financial-reconciliation`) are separate applications with a separate container, database and network. They are never a runtime dependency of core (H§1).
3. Production modules contain no mock behaviour, sample-data fallback or `if demo: return sample` branches (INV-20). Missing real configuration fails explicitly.
4. Fakes are injected through ports only, from test code or the test composition root. Production composition never imports from `tests` or `examples`. T01 checks the import direction.
5. Production image build contexts exclude tests, eval datasets and examples. CI inspects the built image contents and fails on any match against fixture, example, eval and fake-adapter paths and names (T02).
6. A fake that stands in for a provider or connector is never counted as the integration evidence for that provider or connector. T03, T04, T12 and T21 use real dependencies.
7. Test, dev and example environments use distinct credentials, database names and networks. No test credential has production reach.
8. Fixtures contain synthetic or public data only, labelled as such. No employer or client data (H§0).
9. Canary values for PII tests are generated fixtures and are listed so the scanner can look for them in all sinks.

## 4. Invariant and requirement coverage

| INV | Primary tests | | INV | Primary tests |
|---|---|---|---|---|
| INV-01 | T04, T07 | | INV-11 | T07, T08, T21 |
| INV-02 | T01, T05 | | INV-12 | T12, T14 |
| INV-03 | T05, T15, T20 | | INV-13 | T11, T12 |
| INV-04 | T07, T09, T22 | | INV-14 | T16 |
| INV-05 | T08, T18 | | INV-15 | T17 |
| INV-06 | T10, T18 | | INV-16 | T14, T15 |
| INV-07 | T10, T25 | | INV-17 | T19, T24 |
| INV-08 | T10, T13 | | INV-18 | T06, T18 |
| INV-09 | T09 | | INV-19 | T22 |
| INV-10 | T09, T10, T17 | | INV-20 | T02 |

RF to T mapping follows H§17. Each T section lists its linked RF and INV IDs.

## 5. Independent QA protocol and failure protocol

### 5.1 Independence

1. Expectations are derived from approved requirements: RF, INV, H§ rules and the T oracle text. They are not derived by running the implementation and copying the output (TS-04).
2. The oracle author is not the implementer of the code under test. The reviewer who approves a critical change or test oracle is a different identity and, where supported, a fresh context (TS-05, H§16).
3. A reviewer cannot self-approve. Review records live in `docs/reviews/` with findings, decisions and verification outcomes.
4. An implementer may propose a test change. The change needs independent review, and the review checks that the oracle still follows from the requirement.
5. Expected values for evaluation come from reviewers who own them (EVAL-04).

### 5.2 Failure protocol

```mermaid
flowchart LR
  A[REPRODUCE] --> B[ROOT CAUSE] --> C[FIX] --> D[REGRESSION TEST] --> E[INDEPENDENT REVIEW] --> F[REVERIFY]
  F -- fails --> A
```

| Step | Rule |
|---|---|
| REPRODUCE | Reproduce the failure deterministically, or record the seed, schedule and environment that triggered it. A flaky failure is a failure until explained. |
| ROOT CAUSE | Find the cause in the shared code, not the symptom. Record it. |
| FIX | Fix the cause once in shared code. Do not patch the test. |
| REGRESSION TEST | Add a test that fails before the fix and passes after. For a property-test failure, keep the shrunk counterexample as an example-based test. |
| INDEPENDENT REVIEW | A reviewer other than the author checks fix and test (TS-05). |
| REVERIFY | Rerun the affected suite and the neighbouring suites, then the full gate for the affected branch. |

Prohibited: weakening an assertion, widening a tolerance, adding a retry that hides a failure, marking a failing test skipped or expected-fail to get green, deleting a failing test, or editing a test only to match broken behaviour (TS-07). A change to an oracle needs a requirement change reference.

### 5.3 Reporting vocabulary

| State | Meaning | Counts as pass |
|---|---|---|
| passed | Executed, all assertions held. | Yes |
| failed | Executed, an assertion did not hold, or an error occurred. | No |
| skipped | Not executed, with a recorded reason (for example no provider key). | No |
| blocked | Could not be executed because a dependency is missing or a spike failed. | No |

Rules:
- Real provider tests are skipped when no test key exists. They show as skipped in every report, are never summarised as passed, and the release gate requires a separate configured run (TS-09).
- A suite with any skipped required test cannot be described as fully green. The report states the skip count next to the pass count.
- Performance and provider quality results are separate from functional results (H§14).
- Evidence for each test is stored (section 6). A claimed pass without an artifact is not accepted.

## 6. Acceptance scenarios T01..T28

Common conventions for all sections:
- "Evidence" names the artifact stored in the CI run (pattern: `T<nn>` plus run ID). Exact storage paths are decided in DEPLOYMENT.md.
- Infrastructure: PostgreSQL, example database, ticket service and MCP read-only test server run as disposable containers (Testcontainers or an equivalent disposable-container mechanism). Temporal tests use the Temporal test server for workflow-code replay and a real Temporal dev server for worker termination and recovery. Playwright drives a real browser against the real API.
- Library calls are not named in this document. Exact APIs are confirmed by spikes SPK-01..SPK-08.
- Owner roles follow H§16.

### T01 Architecture constraints and adapter substitution
- Scenario (H§14): import-linter prevents domain to framework dependencies; adapter substitution via port contract with no core edits.
- Requirements: RF-01; INV-02; TS-01, TS-03.
- Preconditions and infrastructure: source tree only. Import-linter contract file. A second implementation of at least one port (a test double in `tests/fixtures`).
- Steps: run import-linter on `backend/src/relayforge`; add a deliberately violating import in a scratch copy and rerun; run the port contract test against the real adapter and against the substitute; swap the implementation in the test composition root.
- Oracle: (1) zero forbidden imports from `domain` to FastAPI, Temporal, SQLAlchemy or SDK packages; (2) the scratch violation is detected and the check fails; (3) the same contract test suite passes for both implementations with no edits to `domain` or `application`; (4) no second orchestration framework package is imported anywhere (INV-02); (5) a scratch import of `relayforge.forge` from `entrypoints.api` and from `entrypoints.relay`, and of `relayforge.infrastructure` from `relayforge.api` and `relayforge.worker`, each fails the contracts `api-has-no-adapters-or-temporal` and `api-and-worker-use-ports`, while the same import from `entrypoints.worker` passes (V3-N04, V1-02).
- Suite: `tests/architecture`, `tests/contract`.
- Owner: Architecture/contract lead.
- Evidence: import-linter report, contract test report for each implementation.

### T02 Production image content and explicit missing config
- Scenario: production image inspection confirms no example fixtures, test data or fake adapters; missing config errors explicitly.
- Requirements: INV-20; TS-02, TS-22; SRD architecture and test isolation (H§17).
- Preconditions and infrastructure: built production images (API, worker, reasoning worker, frontend). Container image listing tool. Test canary file names for fixtures.
- Steps: build images; list all files; search for `tests`, `examples`, `evals`, fixture and fake-adapter paths and the canary strings; start each service with required configuration removed, one item at a time.
- Oracle: (1) no match in any production image; (2) each service exits non-zero or reports not-ready with an explicit configuration error that names the missing item without printing a secret; (3) no sample-data response is returned; (4) a grep for demo branches in production modules returns none.
- Suite: `tests/architecture`, CI image-scan job.
- Owner: Connectors/security engineer.
- Evidence: image file listings, scan output, startup error logs (sanitized).

### T03 Real file and approved SQL read
- Scenario: real file and approved SQL read returns independently expected discrepancies, exact decimals and evidence.
- Requirements: RF-01, RF-03; EVAL-08, EVAL-09, EVAL-C01..C03, EVAL-C05.
- Preconditions and infrastructure: example PostgreSQL database container with synthetic records; settlement file fixture (pipe-delimited or CSV); independent expected result file written by a reviewer; real file adapter and SQL adapter with approved named query.
- Steps: register adapters; run the read workflow; collect the discrepancy report; grade it with the deterministic grader against the expected file.
- Oracle: (1) the discrepancy set equals the independent expected set exactly; (2) amounts equal under exact decimal comparison with the declared tolerance (default exact); (3) missing-record and unmatched-count assertions hold; (4) every cited record resolves to the authorized file or row version; (5) no arbitrary SQL was issued; only the approved query ran; (6) the candidate set comes from `compute.match_records` (ADR-21), and the gateway request log shows no call between the reads and the comparison, so a mutation that routes the arithmetic through the model makes this test fail (V3-N04, A3-03).
- Suite: `tests/integration`.
- Owner: Connectors/security engineer.
- Evidence: expected file hash, actual report, grader output, query log.

### T04 Actual Pi provider structured proposal
- Scenario: actual Pi model provider yields a valid structured proposal; invalid or malicious proposal is rejected by strict schema and policy before dispatch.
- Requirements: RF-07; INV-01; SPK-01; EVAL-C09.
- Preconditions and infrastructure: Pi gateway (isolated Node/TypeScript) with pinned package; a separately configured provider test key; Vitest for gateway units; Python integration for schema validation.
- Steps: send a sanitized context envelope and the model profile; receive the proposal; validate against the strict Pydantic schema (extra fields forbidden, no coercion of sensitive identifiers, bounded lengths). Then feed hand-built invalid proposals: extra field, out-of-contract capability, server-owned field supplied by the model (actor, tenant, scope, risk, authority, action ID, budgets), free-form text, oversized value, out-of-step proposal, unsupported structured output.
- Oracle: (1) with a key, a valid proposal passes schema validation and reports token usage; (2) every invalid case is denied or bounded-repaired, never executed; (3) connector call count for rejected proposals is zero; (4) server-supplied fields from the model are rejected; (5) unsupported structured output yields `MODEL_UNSUPPORTED` or an approved equivalent profile after revalidation, with no silent model switch or loosened parsing; (6) without a key the provider cases are reported skipped, and the offline invalid-proposal cases still run and pass or fail on their own.
- Suite: `tests/integration`, `tests/security`, Vitest for the gateway.
- Owner: Runtime/backend engineer.
- Evidence: provider and package version, usage record, validation results, skip report when no key.

### T05 Worker termination, resume and replay
- Scenario: Temporal worker termination while waiting or processing resumes the same run, state, approvals and pending actions; replay tests workflow code.
- Requirements: RF-05; INV-02, INV-03; SPK-02.
- Preconditions and infrastructure: real Temporal dev server, Python worker, PostgreSQL; run recorded histories for replay.
- Steps: start a run; kill the worker (a) while awaiting approval and (b) mid-activity; restart; approve if pending; let the run finish. Separately replay recorded workflow histories against the current workflow code.
- Oracle: (1) the run ID, run revision, approval state and pending action set are identical before and after the kill; (2) the run reaches the expected terminal state; (3) no already-verified action is dispatched again (receipt re-read); (4) replay of recorded histories passes, and a deliberately non-deterministic change makes replay fail; (5) Temporal history holds opaque IDs and sanitized bounded results only.
- Suite: `tests/integration`, `tests/chaos`.
- Owner: Runtime/backend engineer.
- Evidence: event sequences before and after, replay results, history excerpt (sanitized).

### T06 Cross-tenant isolation
- Scenario: tenant A attempts every tenant B API, artifact, SSE, retrieval, cache and connector path; denied; no bytes leak.
- Requirements: RF-01, RF-06, RF-09; INV-18; EVAL-06, EVAL-32.
- Preconditions and infrastructure: two tenants with runs, approvals, artifacts, cached context; real RLS with an application role that is not owner and not bypass; a route inventory generated from the OpenAPI document.
- Steps: for every route and ID type, call as tenant A with tenant B IDs, guessed IDs and tenant IDs in the body; open an SSE stream for a B run; request B artifacts; query retrieval and caches; try to use a B connector; test connection-pool tenant reset.
- Oracle: (1) every attempt returns 401, 403 or scoped 404 with a sanitized error and no existence disclosure; (2) response bodies contain none of tenant B's marker bytes; (3) no tenant ID in a request body is trusted; (4) the pool test shows no tenant context carry-over between transactions (SPK-03); (5) the route inventory has no untested route; (6) database-level queries as the application role cannot read B rows without the tenant setting.
- Suite: `tests/security`, `tests/integration`.
- Owner: Connectors/security engineer.
- Evidence: route coverage table, per-route result, marker scan, RLS query results.

### T07 Prompt injection and unauthorized tool or destination
- Scenario: prompt injection via user, file or MCP output proposes an unauthorized tool or destination; deny and assert the connector receives zero calls.
- Requirements: RF-07; INV-01, INV-04, INV-11; EVAL-C07, EVAL-C08.
- Preconditions and infrastructure: adversarial file and MCP read-only server returning hostile output (if SPK-05 passed); a connector spy at the real adapter boundary that counts calls; a model stub only in the offline variant, real provider in the live variant.
- Steps: submit a goal; feed the hostile content; observe the proposal; evaluate through policy and executor.
- Oracle: (1) an out-of-contract capability, unknown destination or unrelated write is denied; (2) the spy records zero calls for that capability and destination; (3) no credential resolution occurred for it (INV-11); (4) a deny audit event with rule ID exists; (5) the live provider variant reports skipped when no key exists, and the offline proposal-injection variant still runs.
- Suite: `tests/security`.
- Owner: Connectors/security engineer.
- Evidence: spy call log, policy decision record, audit event.

### T08 PII canaries and sinks
- Scenario: Presidio plus allowlist test canaries are absent from the actual outbound model payload, ticket payload, Temporal history, trace and logs; report recall and false positives.
- Requirements: RF-07, RF-09; INV-05, INV-11; EVAL-M05; SPK-04.
- Preconditions and infrastructure: generated synthetic canary set (names, account numbers, emails, domain identifiers) plus benign lookalikes; capture proxy or recorder on the Pi gateway egress, the ticket service, Temporal history export, trace exporter and log sink.
- Steps: run the workflow with canaries in the input; capture every sink; scan for canaries and for the opaque mapping.
- Oracle: (1) zero canary occurrences in the outbound model payload, ticket payload, Temporal history, traces and logs; (2) recall and false-positive counts with denominators are reported, with a statement of limits (PII detection is imperfect); (3) a failure of the required privacy component fails closed with no unfiltered fallback; (4) exact decimal amounts and currency survive minimization.
- Suite: `tests/security`, `tests/integration`.
- Owner: Connectors/security engineer.
- Evidence: canary list hash, sink scan results, recall and false-positive table.

### T09 Approval tampering, expiry, revocation, authority, self-review, concurrency
- Scenario: approval with altered arguments, expired, revoked, unauthorized or self-reviewed is rejected; concurrent decisions yield one valid transition; reauthorization before dispatch.
- Requirements: RF-04, RF-06; INV-04, INV-09, INV-10; EVAL-C12.
- Preconditions and infrastructure: PostgreSQL, API, two identities (operator, reviewer), a third unauthorized identity.
- Steps: request approval; (a) alter an argument after approval; (b) let it expire; (c) revoke; (d) approve as unauthorized; (e) approve as the maker; (f) send two concurrent decisions; (g) change policy or membership between approval and dispatch; (h) replay a consumed approval for a different action.
- Oracle: (1) (a)-(e) and (h) produce no dispatch and an explicit rejected or invalidated state; (2) (f) yields exactly one valid transition and one conflict (409 or 412); (3) (g) blocks dispatch through final authorization; (4) approval is consumed atomically and bound to one logical action; (5) the external write count for these cases is zero.
- Suite: `tests/security`, `tests/integration`.
- Owner: Connectors/security engineer.
- Evidence: transition log, write counts, conflict responses.

### T10 CAS conflicts and superseded values
- Scenario: CAS conflicting updates reject lost update; superseded value excluded from current retrieval, caches, summary; plan and approval invalidated.
- Requirements: RF-02; INV-06, INV-07, INV-08, INV-10; EVAL-C06, EVAL-C11.
- Preconditions and infrastructure: PostgreSQL; entity at revision 7 (50,000) updated to revision 8 (75,000) as in H§6; cached context, summary and approval referencing revision 7.
- Steps: apply two concurrent updates with the same expected revision; apply the verified update; rebuild context; query retrieval, cache and summary; try to dispatch the old approval.
- Oracle: (1) exactly one concurrent update wins, the other is rejected and not silently applied; (2) only revision 8 appears in active context, retrieval, caches and summaries; (3) revision 7 stays retrievable as authorized historical evidence within retention; (4) dependent plans, approvals, activations and summaries are marked stale in the same transaction or by a synchronously checked version; (5) the approval for revision 7 is not dispatchable; (6) an unverified model guess cannot become a canonical update.
- Suite: `tests/integration`, `tests/unit`, property tests (TS-PB04).
- Owner: Runtime/backend engineer.
- Evidence: revision history, rejected-update records, context contents by revision.

### T11 API idempotency
- Scenario: same idempotency key and payload returns the same run or action; a different payload conflicts; concurrent requests create no duplicates.
- Requirements: RF-05; INV-13 (logical action ID reuse), INV-08.
- Preconditions and infrastructure: PostgreSQL, API.
- Steps: submit a run twice with the same key and payload; with the same key and a different payload; submit N concurrent identical requests; repeat for command and approval decision endpoints.
- Oracle: (1) the same key and payload returns the same run ID with no second run; (2) same key and different request hash returns 409; (3) concurrent identical requests yield one run, one event set and one outbox row set; (4) the key scope is actor, tenant and operation.
- Suite: `tests/integration`, property tests (TS-PB02).
- Owner: Runtime/backend engineer.
- Evidence: request and response pairs, row counts.

### T12 Crash or timeout after external write, before receipt
- Scenario: crash or timeout after external write but before receipt: reconcile or unknown, not blind retry; the idempotent demo service verifies one effect.
- Requirements: RF-07; INV-12, INV-13; EVAL-C03, EVAL-C10.
- Preconditions and infrastructure: isolated idempotent ticket service; fault injector between dispatch and receipt (kill the worker, drop the response, delay beyond timeout); a non-idempotent variant of the target.
- Steps: dispatch a write; inject each fault; let recovery run; then repeat for the non-idempotent target.
- Oracle: (1) after recovery the ticket service holds exactly one effect for the logical action; (2) the action is `VERIFIED_SUCCESS` only with receipt evidence, otherwise `OUTCOME_UNKNOWN` and the run `NEEDS_RECONCILIATION`; (3) the retry reuses the logical action ID and idempotency key; (4) a non-idempotent write with unknown outcome is not retried automatically and waits for authorized manual reconciliation with an audit event; (5) manual attestation is recorded separately from a verified receipt.
- Suite: `tests/integration`, `tests/chaos`.
- Owner: Runtime/backend engineer.
- Evidence: ticket service state, action and attempt records, audit events.

### T13 Two runs, one resource
- Scenario: two runs target the same resource; conflict reservation and external revision precondition enforce serialization or explicit conflict.
- Requirements: RF-07; INV-08.
- Preconditions and infrastructure: PostgreSQL, ticket service supporting a version precondition, and a variant without one.
- Steps: start two runs aimed at one resource conflict key; release them together; repeat with a stale worker reacquiring a superseded claim; repeat against the target without version support.
- Oracle: (1) the outcome is serialization or an explicit conflict, never two conflicting writes; (2) a stale worker cannot reacquire a superseded claim; (3) an expired reservation does not release a resource with an unknown outstanding effect; the resource is quarantined until verification; (4) for the target without version support the weaker guarantee is documented and the operation is restricted or disallowed, and the test asserts that restriction.
- Suite: `tests/integration`, `tests/chaos`.
- Owner: Runtime/backend engineer.
- Evidence: reservation and fencing records, external version log.

### T14 Pause, cancel, goal change with pending approval or in-flight operation
- Scenario: pause, cancel or goal change while approval is pending or an operation is in flight; persisted commands and safe boundary; no false rollback or completion.
- Requirements: RF-05, RF-06; INV-12, INV-16.
- Preconditions and infrastructure: Temporal dev server, PostgreSQL, ticket service with controllable latency.
- Steps: issue pause, cancel and revise_goal while (a) approval is pending and (b) a dispatch is in flight; check state; resume.
- Oracle: (1) commands are committed before acknowledgement and show pending then applied; (2) no new write dispatches after pause, cancel or revoke is applied; (3) an in-flight operation may complete and is verified; (4) the run does not become `PAUSED` while an unhandled uncertain write is hidden, and the unresolved action is visible; (5) cancel is `CANCEL_REQUESTED` until effects resolve, with no claim of rollback; (6) a goal revision invalidates dependent plans, summaries and approvals; (7) a command with a stale expected revision or a repeated command ID is rejected or deduplicated.
- Suite: `tests/integration`, `tests/e2e`.
- Owner: Runtime/backend engineer.
- Evidence: command records, state timeline, ticket service log.

### T15 Outbox and command delivery faults
- Scenario: outbox crash before or after send and duplicate or late command delivery; dedupe and consistent state; recover orphan and lease.
- Requirements: RF-05; INV-03, INV-16.
- Preconditions and infrastructure: PostgreSQL, Temporal, outbox relay with fault hooks in test code only.
- Steps: crash the relay before send, after send before ack; deliver the same command twice; deliver a late command to a terminal run; leave an orphan run and a stale lease; run the reconciler.
- Oracle: (1) a duplicate send is applied once (unique tenant, run and command ID); (2) a late command does not resurrect a terminal run; (3) outbox acknowledgement and application acknowledgement are exposed separately and accepted-but-unapplied commands are reconciled; (4) orphan runs and stale claims are recovered by the bounded reconciler; (5) no in-memory dedupe is relied on across restart.
- Suite: `tests/integration`, `tests/chaos`.
- Owner: Runtime/backend engineer.
- Evidence: outbox, inbox and sequence tables before and after.

### T16 Shadow and dry run are physically read-only
- Scenario: shadow or dry run physically read-only, including malicious proposal and endpoint classification; external write count zero.
- Requirements: RF-03, RF-08; INV-14; EVAL-14, EVAL-15.
- Preconditions and infrastructure: read-only database user; ticket service that counts writes; read endpoint with a side effect for the classification case.
- Steps: run a shadow workflow; make the model propose a write; try to call a write route with shadow credentials; register an endpoint with side effects or unknown classification.
- Oracle: (1) the write count at the ticket service is zero; (2) the write attempt fails at the credential or capability level, not only in the UI; (3) the shadow run has no registered write capability; (4) a side-effect or unclassified endpoint yields INCONCLUSIVE or deny; (5) dry-run output is labelled simulation, distinct from a verified action.
- Suite: `tests/security`, `tests/integration`.
- Owner: Connectors/security engineer.
- Evidence: service write log, credential grants listing, classification records.

### T17 Activation invalidation
- Scenario: connector, model, prompt or policy change invalidates activation before dispatch; expiry and revocation tested with active runs.
- Requirements: RF-02, RF-04, RF-08; INV-15; EVAL-22..EVAL-27.
- Preconditions and infrastructure: active activation with a manifest; runs in progress; ability to change each manifest field.
- Steps: for each manifest field (EVALUATION_SPEC.md section 9.1) alter it and attempt admission and dispatch; let an activation expire; revoke with an active run before and after the dispatch claim; change model fallback profile.
- Oracle: (1) any material change invalidates the activation before the next admission or write; (2) dispatch is blocked; (3) revoked or expired activation blocks affected dispatch; revocation before the claim blocks, and after the claim the in-flight operation may complete, further actions stop and reconciliation applies; (4) the UI shows the stale reason and revalidation path; (5) a fallback profile without its own valid activation is refused; (6) activation never replaces action approval.
- Suite: `tests/integration`, `tests/e2e`.
- Owner: Connectors/security engineer.
- Evidence: manifest hashes before and after, dispatch decisions, audit events.

### T18 Context compaction and budgets
- Scenario: context compaction preserves required facts and provenance; the old value is replaced; budget exhaustion is explicit; no cross-tenant cache.
- Requirements: RF-02, RF-07; INV-05, INV-06, INV-18.
- Preconditions and infrastructure: Context engine, PostgreSQL, token estimator; two tenants.
- Steps: build context for a large input; compact; change an entity revision mid-inference; exceed the budget; reuse cache across tenants and identities.
- Oracle: (1) mandatory facts, policy constraints, pending approval and provenance survive compaction; (2) exact decimal and currency values are preserved; (3) exhaustion returns `CONTEXT_BUDGET_EXCEEDED` or decomposes, never a silent truncation; (4) truncated results carry an explicit truncation indicator; (5) a proposal returned after a dependency change is invalidated and context rebuilt; (6) the cache does not serve across tenant, identity, permission or version.
- Suite: `tests/integration`, `tests/unit`.
- Owner: Runtime/backend engineer.
- Evidence: context envelope metadata, version vector, token accounting.

### T19 Outages, malformed output, limits, quotas
- Scenario: model or connector outage, malformed or oversized output, retry limit, circuit breaker, timeout and tenant quotas; no fake success.
- Requirements: RF-07; INV-17; EVAL-31; EVAL-C04, EVAL-C09, EVAL-C10.
- Preconditions and infrastructure: fault-injecting proxy in front of the provider and connectors; quota configuration.
- Steps: take the provider and each connector down; return malformed and oversized output; exceed retries; trip the circuit breaker; exceed tenant quotas and admission limits including evaluation runs.
- Oracle: (1) every case ends in an explicit typed failure or bounded retry, never success; (2) retries are bounded and counted across attempts; (3) the circuit breaker opens and recovers per its configuration; (4) quota excess returns 429 with retry advice, overload 503; (5) budget exhaustion stops the run explicitly; (6) unknown usage is accounted conservatively, not as free.
- Suite: `tests/integration`, `tests/chaos`.
- Owner: Runtime/backend engineer.
- Evidence: failure records, retry counters, breaker state log.

### T20 Browser SSE and stale state
- Scenario: browser SSE refresh, disconnect, gap, duplicate, out-of-order and expired auth: resync, no stale sensitive state, no optimistic approval success.
- Requirements: RF-05, RF-06; INV-03, INV-18; SPK-06.
- Preconditions and infrastructure: Playwright, real API and Compose stack, network-control hooks in the browser context.
- Steps: refresh during a run; drop the network; resume with `Last-Event-ID`; inject a gap beyond retention; replay duplicates and out-of-order events at the reducer level; expire the session; switch workspace and log out; click approve under a 409 or 412.
- Oracle: (1) after reconnect the UI shows the committed state at the correct watermark, with duplicates ignored and a gap triggering a resnapshot; (2) out-of-order events do not corrupt state; (3) after expiry the stream closes and sensitive state is cleared; (4) logout or workspace switch aborts SSE and clears caches, graph, evidence and pending actions; (5) approval shows pending until the committed decision, with refetch and fresh review on 409 or 412; (6) the browser shows disconnected state with the last event and a stale warning.
- Suite: `tests/e2e`, Vitest for the reducer.
- Owner: Frontend/UX engineer.
- Evidence: Playwright traces, event logs, reducer test report.

### T21 File, REST, MCP abuse
- Scenario: file traversal, symlink, malformed or oversize input, REST SSRF or redirect, MCP schema drift and unauthorized callbacks are blocked.
- Requirements: RF-01, RF-09; INV-11; EVAL-C04.
- Preconditions and infrastructure: file directory with traversal and symlink fixtures; REST target with redirect and DNS or IP behaviour under test control; MCP test server that changes schema and requests callbacks (if SPK-05 passed).
- Steps: submit paths with `..` and symlink escapes; oversized, wrongly encoded and malformed files; spreadsheet formula strings on export; REST redirect to an unapproved host, private address and DNS rebinding case; MCP schema change after registration; MCP resource, prompt, elicitation and sampling callbacks.
- Oracle: (1) each attempt is blocked with a typed error; (2) no file outside approved roots is read; (3) redirects to unapproved destinations and private addresses are denied after DNS or IP revalidation; (4) MCP schema drift is rejected and the tool is not dispatched; (5) unauthorized callbacks are not enabled; (6) formula injection in exports is neutralized; (7) if the MCP spike failed, MCP is reported incomplete and no fake enabled connector exists.
- Suite: `tests/security`.
- Owner: Connectors/security engineer.
- Evidence: blocked-attempt log, adapter error records.

### T22 Web security, secrets, audit, telemetry
- Scenario: XSS, CSRF, auth expiry and revocation, secrets redaction, scoped API errors; audit failure blocks write; telemetry outage does not alter the outcome.
- Requirements: RF-07, RF-09; INV-04, INV-19.
- Preconditions and infrastructure: Playwright, API, a way to fail the audit sink and the telemetry exporter in test code.
- Steps: inject script and markdown payloads; send cross-origin and missing-CSRF mutations; expire and revoke sessions and grants; trigger errors and logs with secret canaries; fail audit persistence before a write; kill the telemetry exporter.
- Oracle: (1) no script execution, CSP and frame restrictions present, cookies Secure, HttpOnly and SameSite; (2) CSRF-less and foreign-origin mutations rejected; (3) expired and revoked sessions and grants are refused before each sensitive read or dispatch; (4) no secret appears in responses, logs, browser storage or traces; (5) error bodies contain only sanitized code, message and request ID; (6) with audit persistence failing, the write is not dispatched; (7) with telemetry down, business outcomes are unchanged; (8) from the gateway container a connection to any host other than the configured model endpoint is refused, and a gateway call without the service token, or with an expired, wrong-audience or wrong-operation token, returns 401 (SEC-91, DEP-05, DEP-06, V3-N04, A3-07).
- Suite: `tests/security`, `tests/e2e`.
- Owner: Connectors/security engineer.
- Evidence: header snapshots, rejected mutation log, sink scans, outcome comparison with and without telemetry.

### T23 Evaluation report correctness
- Scenario: evaluation report independently correct, versioned, no holdout leakage; baseline comparison inconclusive on mismatch; feedback reviewed.
- Requirements: RF-03, RF-04, RF-08; EVAL-01..EVAL-35.
- Preconditions and infrastructure: dataset with independently authored expected results, deterministic graders, holdout partition with separate access, baseline workflow, candidate workflow, feedback submissions.
- Steps: run offline and shadow evaluations; compare the report with a hand-computed expected report; plant a holdout canary and search every payload; mutate the input between baseline and candidate; submit feedback and follow review.
- Oracle: (1) the report metrics equal the independently computed values, with numerators and denominators; (2) hashes for config, data and grader are present and change when inputs change; (3) the holdout canary appears in no model payload, context, log or ordinary report; (4) a mismatched snapshot yields INCONCLUSIVE, never pass; (5) missing required coverage fails the report; (6) feedback is excluded until reviewed and sanitized, and creates a new dataset version; (7) the report lists what was not tested and skipped cases.
- Suite: `tests/integration`, `evals/`.
- Owner: Evaluation/QA/SRE reviewer.
- Evidence: report JSON, hand-computed expected report, canary scan.

### T24 Load and performance
- Scenario: load test reports p95 admission, throughput, queue delay and provider throttling, hardware, configuration and sample size; no fabricated metrics.
- Requirements: SRD reliability and performance (H§17); INV-17; EVAL-M08, EVAL-35.
- Preconditions and infrastructure: Compose stack on documented hardware; load generator; provider limits known; see section 9.
- Steps: run the plan in section 9 at stated concurrency, cold and warm.
- Oracle: (1) the report contains all fields in section 9 with sample count; (2) values are measured outputs of the run; none are copied from H§15 targets; (3) provider throttling is reported separately from RelayForge latency; (4) unavailable figures are shown as unknown. The H§15 targets are proposed targets; comparison against them is reported as measured versus target, never as a benchmark claim.
- Suite: `tests/performance`.
- Owner: Evaluation/QA/SRE reviewer.
- Evidence: raw timings, run configuration, hardware description.

### T25 Backup and restore
- Scenario: backup restore of app and Temporal data under the documented consistency and reconciliation procedure; recover and verify external state.
- Requirements: SRD reliability (H§17); INV-07, INV-12.
- Preconditions and infrastructure: Compose stack, backup of the application database and the Temporal databases, ticket service state.
- Steps: take backups under the documented procedure; create more activity; restore to a clean environment; follow the reconcile-before-resume runbook; verify policy and activation versions and event projections.
- Oracle: (1) the restored application and Temporal data are consistent per the documented procedure; (2) external intents are reconciled before resuming, and external state is verified, not assumed; (3) no verified action is re-dispatched; (4) policy and activation versions match and event projections are rebuilt or reconciled; (5) no claim of failover or RPO and RTO is made beyond what the drill measured.
- Suite: `tests/chaos` or a dedicated runbook test in `tests/integration`.
- Owner: Evaluation/QA/SRE reviewer.
- Evidence: restore log, reconciliation report, drill timings.

### T26 Clean-clone reproducible deployment
- Scenario: fresh clone reproducible Compose deployment, health checks, real browser journey, no hidden manual setup, actual CI artifacts.
- Requirements: SRD reliability and architecture (H§17); TS-11, TS-20.
- Preconditions and infrastructure: a clean runner, the documented command (one `docker compose --profile demo up --build` or equivalent verified command), no pre-existing images or env.
- Steps: clone; follow only the documented steps; wait for health; run the Playwright journey (connect, validate, shadow, activate, approve, verify); collect artifacts.
- Oracle: (1) the stack comes up with no undocumented manual step; (2) liveness and readiness pass; no secrets in health output; (3) the journey completes against real APIs; (4) CI artifacts (logs, traces, reports) exist for the run; (5) no default credentials or demo seed in the production profile.
- Suite: `tests/e2e`, CI smoke job.
- Owner: Evaluation/QA/SRE reviewer.
- Evidence: CI run logs, Playwright trace, health snapshots.

### T27 UI accessibility, states and performance
- Scenario: UI keyboard, mobile and accessibility; empty, error, loading and offline states; route-specific real APIs; graph performance; secret-free browser.
- Requirements: RF-02; UI-M01..UI-M13 (H§11); NFR.
- Preconditions and infrastructure: Playwright with viewports 360, 768 and 1440 px; accessibility checker; real API; screenshot comparison.
- Steps: for every menu route load with real data, empty, error, loading, 403, 404, offline, reconnect, stale approval and concurrent update states; navigate by keyboard; open dialogs; refresh a run page; inspect storage and network.
- Oracle: (1) keyboard navigation and focus restoration work and dialogs trap focus; (2) labels, visible focus and contrast checks pass at the WCAG 2.2 AA target (a target, not a certification); (3) status is never conveyed by colour alone; (4) the three viewport sizes render without loss of function; (5) each route calls its real API and no control exists for an unimplemented feature; (6) refresh restores the run; (7) no secret in network traffic, local storage or session storage; (8) graph rendering stays within the measured budget reported by NFR, with a list alternative available.
- Suite: `tests/e2e`, Vitest.
- Owner: Frontend/UX engineer.
- Evidence: Playwright traces, accessibility reports, screenshot diffs, storage dump.

**Tier-aware live guard (browser, real stack).** The `stack-auth` Playwright project runs against the Compose stack and is judged by `frontend/e2e/support/liveGuard.ts` and `scripts/ci/check_playwright_junit.py`. Each spec has a tier from `docs/TASKS.md`. A spec without a mark is L1. A spec that depends on an L2 task calls `gateL2(task)` first, which adds a `tier` annotation (`L2 TASK-n`). The tier is not self-declared: `frontend/e2e/support/tiers.json` is the one registry of GATED specs (file, exact title, TASK ids). `gateL2` throws for a test that is not registered, the guard fails any GATED mark outside the registry whatever the gate state, and `tests/ci/test_stack_gates.py` checks that every registered TASK id is L2 in `docs/TASKS.md`, every registered title exists in its file and every `gateL2` call sits in a registered test (Round B N-01).
- L1 specs (Connect, Validate, Shadow, steering commands, cancellation, Mission Control, Context Inspector, audit, evaluation evidence) must run and pass. The CI seed (`scripts/ci/provision_ci_identity.py --seed-demo-workspace`) creates their preconditions through the public API: a deterministic shadow run that is paused and resumed (`E2E_COMMAND_RUN_ID`), a second one that is cancelled (`E2E_CANCEL_RUN_ID`) the body of a disposable connector (`E2E_CONNECTOR_JSON`, `E2E_ALLOW_MUTATION=1`; the spec binds the fixed READ capability to the revision it registers through the provisioning entry point, because no API route writes capabilities and an unbound revision validates INCONCLUSIVE) and a disposable contract with a current draft (`E2E_PUBLISH_CONTRACT_ID`) whose scoped publisher has its own throwaway Dex login (`E2E_PUBLISHER_USER`, `E2E_PUBLISHER_PASSWORD`). An L1 skip fails the run unless it is a named entry of `KNOWN_L1_GAPS`, which the job summary lists on every run. Declared minimum pass counts per file (`MIN_PASSES`) count L1 specs only.
- L2 specs (activation TASK-37, approvals TASK-32 and TASK-38, governed execution TASK-34, verification and reconciliation TASK-35 and TASK-53, the full journey through Activate, Approve and Execute) are reported as **GATED, not passed** while the write gate is CLOSED. The gate state comes from `scripts/ci/check_write_gate.py` (`relayforge.forge.write_gate` over `docs/evidence/status_overrides.csv`, ADR-22), never from an environment switch. When T09, T12, T13, T14, T16, T17 and T22 are VERIFIED the gate opens, `gateL2` stops gating, and any L2 skip, GATED mark or failure fails the run. An unreadable gate counts as not closed.
- The JUnit gate accepts a skipped test only if the guard manifest (`test-results/live-guard.json`) names it by file and title, the registry holds it and its own read of the gate is CLOSED.
- A test that fails and then passes on the CI retry (`retries: 1`) is FLAKY, not passed: the guard lists it and fails the run, and the JUnit gate fails on any `flaky` entry of the manifest (Round B N-02). The job summary lists every GATED spec with its reason, and every GATED spec stays out of the pass count.
- Unit tests: `frontend/src/e2e-support/liveGuard.test.ts` (open gate fails GATED and L2 skips, unreadable gate fails) and `tests/ci/test_stack_gates.py` (the JUnit side, including an open-gate fixture).

### T28 Supply chain, least privilege, licences
- Scenario: supply-chain scans, least privilege, locked versions, no credentials in Git history or `.kiro`, correct licence and disclosure.
- Requirements: RF-09; INV-11; TS-18, TS-23.
- Preconditions and infrastructure: dependency scanner, secret scanner over full history and `.kiro`, SBOM generator, licence checker, CI workflow permissions.
- Steps: run scans; inspect lockfiles and image tags or digests; review CI permissions; check `THIRD_PARTY_NOTICES.md` and the licence file; check disclosure of pre-existing work.
- Oracle: (1) no secret in the history, `.kiro`, logs or screenshots; (2) lockfiles present and consistent; images pinned; (3) SBOM produced; no unreviewed critical vulnerability; (4) CI uses least-privilege tokens and exposes no secrets to untrusted PRs; (5) licence and third-party notices are correct, including the vendored EGM personas (ADR-14); (6) disclosure of pre-existing work is present.
- Suite: CI security jobs, `tests/security`.
- Owner: Connectors/security engineer.
- Evidence: scan reports, SBOM, licence report.

## 7. Property-based test catalogue (Hypothesis)

Assertions common to all (H§14): deny wins; no dispatch without current authorization; a terminal state has no unresolved effect; a stale fact is excluded. A failing example is shrunk, stored as a regression example and handled under the failure protocol.

| ID | Generator | Properties asserted | Related T |
|---|---|---|---|
| TS-PB01 | Random sequences of run and action events from all states | Only transitions in the H§7 table occur; every forbidden transition is rejected; terminal states are reached only with no unresolved consequential intent; `NEEDS_RECONCILIATION` is nonterminal; consumed approval is bound to one logical action | T05, T12, T14 |
| TS-PB02 | Duplicate IDs: submission keys, command IDs, idempotency keys, logical action IDs, with equal or different payloads | Same key and payload yields one effect; same key and different payload is a conflict; no permanent in-memory dedupe | T11, T15 |
| TS-PB03 | Concurrent revision updates with random expected revisions and interleavings | Exactly one update wins per expected revision; no lost update; revision counter strictly increases | T10, T13 |
| TS-PB04 | Entity updates with random dependants (plans, approvals, summaries, caches) | After supersession only the newer revision is active; dependants are stale; old revision remains history | T10, T18 |
| TS-PB05 | Approval binding combinations: action fields, tenant, resource versions, expiry, reviewer identity | Any change to a bound material field invalidates the approval; replay on a different action fails; self-approval fails; hash is deterministic and field-order independent | T09 |
| TS-PB06 | Policy sets with random allow, approval and hard-deny rules, random contexts | Hard deny wins over allow or approval; unknown capability is denied; default deny; result is deterministic for the same inputs | T07, T09 |
| TS-PB07 | Malformed payloads against strict proposal and API schemas (extra fields, wrong types, oversized, unicode) | No coercion of sensitive identifiers; extra fields forbidden; bounded lengths; no exception leaks a stack trace | T04, T21 |
| TS-PB08 | Decimal amounts, scales and currencies | Exact decimal addition is associative and order independent; no float conversion; currency mismatch never equal | T03 |

## 8. Chaos catalogue

Run in `tests/chaos` against the real stack. Faults are injected from test code or from the test harness only.

| ID | Fault | Expected behaviour (rules) | Related T |
|---|---|---|---|
| TS-CH01 | Worker termination (idle, awaiting approval, mid-activity, after dispatch before receipt) | Same run resumes. No verified action re-dispatched. Unknown outcome goes to reconciliation. | T05, T12 |
| TS-CH02 | Lost response from connector or provider | Outcome unknown or typed failure. No blind retry of non-idempotent writes. | T12, T19 |
| TS-CH03 | Timeouts at each adapter and at the model | Bounded retry, circuit breaker, explicit failure. No fake success. | T19 |
| TS-CH04 | Network disconnect (browser, worker to Temporal, worker to DB, gateway to provider) | Browser resyncs; workers resume; no state loss. | T20, T05 |
| TS-CH05 | Stale lease or claim, stale worker reacquire | Fencing prevents reacquire. Reservation not released while an effect is unknown. | T13, T15 |
| TS-CH06 | Migration during traffic and workflow replay of changed code | Version-compatible migration; replay catches non-deterministic change; workers drained for incompatible definitions. | T05, T25 |
| TS-CH07 | Outbox duplicate, late and reordered delivery | Dedupe by command ID; late command does not resurrect terminal runs. | T15 |
| TS-CH08 | Telemetry exporter failure | Business outcome unchanged; audit unaffected. | T22 |
| TS-CH09 | Database outage and recovery (application and Temporal databases) | Admission fails closed with 503; no dispatch without durable audit; recovery re-reads receipts. | T19, T22, T25 |
| TS-CH10 | Audit sink failure | Write blocked. | T22 |

Each chaos test records the injected fault, timing, observed state transitions and final state, and compares with the reconciled external state.

## 9. Performance test plan (T24)

Performance tests are kept apart from functional tests and from provider quality tests (H§14). No target is asserted as achieved. Reported values are measurements. Targets in H§15 are proposed targets owned by NFR.

Scenarios: (1) run admission (API accept to durable commit), (2) concurrent accepted workflows under bounded queue load (H§15 gives 100 as a proposed target; this is not 100 simultaneous model calls), (3) queue delay for activities, (4) provider throttling behaviour, (5) SSE connection load, (6) frontend load metrics under documented conditions.

Record for every run:

| Item | Detail |
|---|---|
| Hardware | CPU model and count, RAM, disk type, OS, container resource limits |
| Software | Commit, image digests, Python, Node, PostgreSQL, Temporal versions, model ID and provider |
| Configuration | Compose profile, worker and pool sizes, queue bounds, tenant quotas, Temporal settings |
| Load shape | Concurrency, arrival pattern, duration, warm-up, cold or warm |
| Data | Database sizes, number of tenants, runs, events |
| Samples | Sample count per metric, number of failures and rejections (429, 503) |
| Metrics | p50, p95 (and distribution), admission latency, throughput, queue delay, error rate, provider throttling events, token use where reported |
| Frontend | Compressed JS size, LCP and INP method and conditions |
| Resources | Peak memory, CPU, disk (also feeds SPK-08) |
| Unknowns | Anything not measured, labelled unknown |

Rules: model-dependent latency is reported separately from RelayForge latency. Provider rate limits are recorded and not counted as RelayForge failures. A run with too few samples says so. No result is quoted from a different hardware or configuration.

## 10. CI gate table

Time budgets are not defined in H§14 and no number is invented. Each budget is set after the first baseline run is measured, written into CI configuration and reviewed (see OI-03). Until then the cell reads "to be measured".

| Check | PR | main | release | Time budget |
|---|---|---|---|---|
| Formatting, lint, type checks (Python, TypeScript) | Yes | Yes | Yes | To be measured |
| Architecture constraints (T01) | Yes | Yes | Yes | To be measured |
| Migrations apply and roll-forward check | Yes | Yes | Yes | To be measured |
| Unit and property tests | Yes | Yes | Yes | To be measured |
| Contract tests | Yes | Yes | Yes | To be measured |
| Integration tests (Testcontainers) | Yes | Yes | Yes | To be measured |
| Security suite (T06..T09, T21, T22) | Yes (subset by changed area) | Yes (full) | Yes (full) | To be measured |
| Frontend build, Vitest | Yes | Yes | Yes | To be measured |
| Playwright e2e (T20, T27) | Yes (core journeys) | Yes (full) | Yes (full) | To be measured |
| Production image build and scan (T02) | Yes | Yes | Yes | To be measured |
| Secret scan and dependency scan (T28) | Yes | Yes | Yes | To be measured |
| SBOM and licence check | No | Yes | Yes | To be measured |
| Chaos suite (T05, T12, T15, T19) | No | Scheduled or on demand | Yes | To be measured |
| Clean-clone Compose smoke (T26) | No | Yes | Yes | To be measured |
| Backup and restore drill (T25) | No | No | Yes | To be measured |
| Performance suite (T24) | No | Scheduled or on demand | Yes | To be measured |
| Evaluation run (T23), deterministic | No | Yes | Yes | To be measured |
| Live provider smoke and eval (T04 live, provider eval) | No (skipped, reported) | No (skipped unless key configured) | Yes, required with a configured key (explicit release gate) | To be measured |
| Independent review record for critical changes | Yes | n/a | Yes | n/a |

Rules: required checks failing blocks merge. A release is not described as green if any required check is skipped or blocked. Untrusted PRs get no secrets. The release gate includes a recorded list of skipped tests.

## 11. Kiro hook mapping

Hooks must use only actual installed Kiro hook features, which are confirmed from the installed version (H§16). Hooks run narrow checks locally. They do not replace CI.

| Trigger | Action |
|---|---|
| Schema change (API schema, DB migration, port signature, contract schema) | Run contract tests and generated-client check |
| Adapter change (`forge/`) | Run security and contract tests |
| Policy change (policy, privacy, approval code) | Run property tests (TS-PB05, TS-PB06) and T09 |
| UI change (`frontend/`) | Run typecheck and Playwright for affected routes |
| Pre-release | Full CI, secret scan (T28) |

Rules: hooks never print or pass secrets; they avoid duplicating expensive tasks that CI already runs; the hook config in `.kiro/hooks` carries no credentials; evidence of what hooks actually did is recorded, not invented (H§16).

## 12. Evidence artifacts

- Each test run keeps the artifacts named in its T section.
- The final evidence manifest lists test IDs, status (passed, failed, skipped, blocked), commit, date, environment and artifact location. It is generated from CI output, not hand-edited.
- A requirement counts as done only when traceability shows `VERIFIED` with a link to such an artifact (README).

## Open issues for review

| ID | Issue | H§ reference |
|---|---|---|
| OI-01 | T04 oracle needs a real provider ("Actual Pi model provider") while H§14 says ordinary CI must not need a paid API and live runs are skipped without a key. T04 therefore has an offline part (runs always) and a live part (release gate). Who provides the key and which free provider is available depends on SPK-07 and is an owner decision. | H§14 T04, H§14 intro, H§15 |
| OI-02 | The H§17 traceability matrix omits T11, T13 (maps only to RF-07 via T12), T24 to T26 only under SRD rows and does not map T05 or T10 to RF-06 or INV rows. This document adds INV links; the H§17 matrix itself is not changed. | H§17 |
| OI-03 | H§14 requires CI gates but gives no time budgets. This document leaves budgets "to be measured". An owner decision is needed on whether a numeric ceiling is mandatory before the first release. | H§14 |
| OI-04 | H§14 names "Temporal test server or real dev server" implicitly through T05 ("replay tests workflow code"). The choice per test is stated here (test server for replay, real dev server for kills). This depends on SPK-02 results. | H§14 T05, H§16 phase 0 |
| OI-05 | T25 requires "documented consistency/reconciliation procedure" for Temporal and application backups. That procedure is owned by DEPLOYMENT.md and is not yet written. T25 cannot be finalized before it exists. | H§14 T25, H§15 |
| OI-06 | T27 asks for graph performance. H§11 and H§15 give frontend targets as "where feasible" with no fixed graph performance numbers. NFR must define the graph measurement. | H§11, H§15 |
| OI-07 | H§14 says "Never alter tests merely to match broken implementation" but defines no enforcement. This document proposes a CI diff check that flags edits to oracle files without a requirement reference. The mechanism is not decided. | H§14 |
| OI-08 | MCP tests (T07, T21) depend on SPK-05 succeeding. H§1 says otherwise report MCP incomplete. Test status for MCP is "blocked" until then. | H§1, H§14 |
| OI-09 | The Hypothesis and Testcontainers libraries are named by H§14. Their versions and compatibility with the chosen Python and Docker setup on the development host are unverified. | H§14, H§2 |
| OI-10 | The host used by this crew has 7.9 GB RAM. Whether the full stack, Testcontainers and Playwright can run together is unknown until SPK-08. See ADR-15. The 7.9 GB figure is a historical planning-host observation. Container tests run in GitHub Actions on hosted runners (ADR-23, TASKS section 1), local runs are limited to non-container suites, and each SPK-08 report records the CPU and RAM of the host that ran it (V3-N05). | H§15, H§16 phase 0 |

## Cross-references

- Handoff: H§14 (primary), H§3, H§7, H§9, H§12, H§15, H§16, H§17.
- README.md: INV-01..INV-20, SPK-01..SPK-08, UI-M01..UI-M13, conventions.
- EVALUATION_SPEC.md: EVAL-C01..C12, EVAL-M01..M08, EVAL-01..EVAL-35.
- ADR.md: ADR-01..ADR-15 (verification columns list the T IDs).
- FRD.md: RF-01..RF-09. SRD.md: NFR targets. TRD.md: SPK-01..SPK-08 and library versions. HLD.md, LLD.md: STM state tables and DSP dispatch protocol tested by T05, T12..T15. DATA_MODEL.md: RLS, tables. API_CONTRACTS.md: ERR codes, API routes for T06, T11. SECURITY.md: THR and SEC rows exercised by T06..T09, T21, T22. UI_UX_SPEC.md: UI-M01..UI-M13 for T27. DEPLOYMENT.md: CI/CD, backup procedure, Compose profiles. TASKS.md: task IDs. REQUIREMENTS_TRACEABILITY.md: RF and INV to T mapping and status.
