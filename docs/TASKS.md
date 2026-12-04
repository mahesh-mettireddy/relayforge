# RelayForge task graph

Status: baseline for execution. Derived from H§16 (phases), ADR-22 (tiers L1, L2, L3) and ADR-23 (CI laboratory). Owns ID prefix `TASK`. Nothing here is built unless the Status column says VERIFIED with a link.

Status vocabulary: `NOT_STARTED`, `IN_PROGRESS`, `VERIFIED`, `FAILED`, `BLOCKED`, `DEFERRED`. A task is VERIFIED only when its exit workflow ran green on the exact commit and the run is linked in `docs/evidence/status_overrides.csv`. A skipped job is NOT_STARTED, never VERIFIED.

Customer workflow that sets the critical path: **Connect → Validate → Shadow → Activate → Execute → Verify.**

## 1. Rules for parallel work

- Contract freeze comes first. After `TASK-05` the OpenAPI, ports (PORT-01..38) and DATA_MODEL names are frozen. A change needs an ADR and a note in the affected tasks. While TASK-04 is pending the freeze is provisional: development branches may build on it, rework risk is accepted by the engineering owner, and nothing built on it is promoted to `main` before TASK-04 is DONE.
- Minimum authorization in L1: every read path needs identity, tenant scope, default-deny policy (TASK-31) and privacy validation (TASK-24). Authorization is not postponed to L2.
- Review gate: security-sensitive modules (auth, RLS, policy, approvals, executor, privacy, adapters) are not promoted to `main` until their review is recorded as done (REVIEWS.md) and their security gate test is VERIFIED. If no independent reviewer exists, the review stays `PENDING_INDEPENDENT_REVIEW`. Author-side checks do not replace it.
- Isolated, non-production spikes (`spikes/`) and independent foundations (CI, config, scaffolding) may proceed before documentation review is complete. They are not imported by production code.
- One owner per migration and per shared schema. Two tasks never edit the same migration at once.
- All heavy verification runs in GitHub Actions (ADR-23). Local work is limited to edit, unit test, lint and type check.
- Maximum two concurrent workers on the development host until a resource measurement allows more.

## 2. Waves

| Wave | Tasks | Gate to leave the wave |
|---|---|---|
| W0 Documentation and CI baseline | TASK-01..06, TASK-56 | `ci-fast` docs job green, SPK-03 green, review records current |
| W1 Spikes and foundations | TASK-07..16 | SPK results recorded. `ci-fast` green for backend, gateway |
| W2 L1 Shadow (Connect, Validate, Shadow) | TASK-17..30, TASK-31, TASK-33, TASK-55 | T01, T02, T03, T06, T08, T11, T16, T21, T23 green in CI |
| W3 L2 Governed write (Activate, Execute, Verify) | TASK-32, TASK-34..42, TASK-53 | T09, T10, T12, T13, T14, T15, T17, T22 green. Write capability registered only after the ADR-22 list is VERIFIED |
| W4 L3 Breadth and release | TASK-43..52 | T18..T20, T24..T28 green, `ci-release` green |

## 2.1 Gates

The four gates are separate. A later gate never appears in the prerequisites of an earlier one.

| Gate | Meaning | Prerequisite tasks | Checked by |
|---|---|---|---|
| G0 Documentation baseline | Documents consistent, contract baseline set, spike evidence recorded | TASK-01, TASK-02, TASK-03, TASK-05 | `ci-fast` docs job |
| G1 Development integration | Branch CI green for the code that exists. Runs on development branches without secrets | per task exit tests | `ci-fast`, `ci-integration`, `ci-security`, `ci-browser`, `ci-reliability`, spike workflows |
| G2 Security promotion | Independent review done and production tenant isolation proven. Required before anything is promoted to `main` | TASK-04, TASK-56, TASK-42 for security-sensitive modules | REVIEWS.md and `ci-security` (T06) |
| G3 Release | Every mandatory stage VERIFIED on the exact commit | TASK-51 | `ci-release` |

TASK-06 (bootstrap `main`) needs G0 and G2 evidence (TASK-01..05, TASK-56) and never needs G3. G3 needs TASK-06.

## 3. Tasks

`Tier` is L1, L2 or L3. `Depends` lists task IDs. `Exit test` names the workflow that must be green.

### W0 Documentation and CI baseline

| ID | Task | Tier | Depends | Exit test | Status |
|---|---|---|---|---|---|
| TASK-01 | CA-3 corrections across LLD, DATA_MODEL, API_CONTRACTS (A2) | L1 | none | `ci-fast` docs job | VERIFIED for checks (docs job green). Independent review PENDING (TASK-04) |
| TASK-02 | SPK-03 RLS and relay isolation on PostgreSQL 16 (`spikes/spk03-rls`). Spike only | L1 | TASK-01 | `spk-03-rls` | VERIFIED as a spike: 37 passed, 0 failed, 0 skipped, [run](https://github.com/mahesh-mettireddy/relayforge/actions/runs/46802325893). Does not close A2 |
| TASK-03 | Traceability generator, status overrides, release gate | L1 | none | `ci-fast`, `ci-release` | IN_PROGRESS |
| TASK-04 | Round A verification review (3 fresh-context reviewers) | L1 | TASK-01 | REVIEWS.md | BLOCKED (no independent reviewer available) |
| TASK-05 | Contract freeze: OpenAPI skeleton generated from API_CONTRACTS, ports, schema names. Provisional freeze on development branches while TASK-04 is pending (section 1) | L1 | TASK-01 | `ci-fast` | VERIFIED for checks on a provisional freeze: `ci-fast` docs (including the OpenAPI drift check), backend (14 tests, 7 contracts kept) and gateway (60 tests) green on 38c56d1, [run](https://github.com/mahesh-mettireddy/relayforge/actions/runs/46813123295). Independent review PENDING (TASK-04), so the freeze stays provisional |
| TASK-06 | Bootstrap `main` from the verified baseline via pull request | L1 | TASK-01, TASK-02, TASK-03, TASK-04, TASK-05, TASK-56 | branch protection and `ci-release` | BLOCKED until TASK-04 (independent review) is DONE and TASK-56 closes A2 |
| TASK-56 | A2 closure: T06 passes on the production migrations and the independent review of DATA_MODEL, LLD relay sections and the grant matrix is recorded | L1 | TASK-18, TASK-04 | `ci-security` (T06) and REVIEWS.md | NOT_STARTED. A2 stays OPEN until this is VERIFIED |

### W1 Spikes and foundations

| ID | Task | Tier | Depends | Exit test | Status |
|---|---|---|---|---|---|
| TASK-07 | SPK-02 Temporal Python SDK: workflow, activity, approval signal, worker kill and resume, replay, start policy names (D-A18) | L1 | none | `spk-02-temporal` | VERIFIED as a spike: 6 passed, 0 failed, 0 skipped on Python 3.11 and 3.12, on ca37ce5, [run](https://github.com/mahesh-mettireddy/relayforge/actions/runs/46812634696). Uses the Temporal CLI dev server with in-memory persistence, so the `temporalio/server` image pin on PostgreSQL 16, workflow-task latency under Presidio load and worker kill during an in-flight activity are not verified |
| TASK-08 | SPK-01 Pi `@earendil-works/pi-ai` strict structured proposal with usage | L1 | none | `ci-eval` (needs key) else BLOCKED | BLOCKED (no `RELAYFORGE_MODEL_API_KEY` in the `model-eval` environment). Provider adapter on `@earendil-works/pi-ai` 1.7.0, strict proposal parsing and provider-only usage are implemented and tested against a local wire-format server (test code only). The live check `scripts/eval/spk01_proposal.py` runs in the `ci-eval` spikes job requested in `docs/interface-requests/ci-eval.patch`; no trusted run has executed |
| TASK-09 | SPK-04 Presidio and spaCy model: canary detection, fail closed when the model is absent | L1 | none | `spk-04-presidio` | VERIFIED as a spike: 5 passed, 0 failed, 0 skipped on 9e873e9, [run](https://github.com/mahesh-mettireddy/relayforge/actions/runs/46813121415). The first run on 6278024 failed on import (missing `click`), fixed by pinning `typer` and `click`, [failed run](https://github.com/mahesh-mettireddy/relayforge/actions/runs/46812629123). Measured gaps for TASK-24 (small canary set, see `spikes/spk04-presidio/RESULT.md`): emails on non-public suffixes (`.test`, `.internal`) are not detected and masking leaves the local part in the output; URL canary labelled PERSON; US_SSN 1/2; DATE_TIME false positives on benign text. Thresholds remain open (EVALUATION_SPEC OI-01) |
| TASK-10 | SPK-05 real SQL, file, REST (ticket service) and MCP read-only tool | L1 | none | `spk-05-connectors` | VERIFIED as a spike: 23 passed, 0 failed, 0 skipped on 7f93ab3, [run](https://github.com/mahesh-mettireddy/relayforge/actions/runs/46812620315). Includes the 8 SQL tests that had never run before CI. Not covered: REST private-address policy and DNS revalidation, MCP authentication and callback disabling, circuit breakers. No spike code is a production adapter |
| TASK-11 | SPK-06 SSE reconnect with `Last-Event-ID` through the pool | L1 | TASK-02 | `spk-06-sse` | VERIFIED as a spike: 11 passed, 0 failed, 0 skipped on 098b446 against the PostgreSQL service container, [run](https://github.com/mahesh-mettireddy/relayforge/actions/runs/46812641972). Not verified: streaming through Caddy with buffering off and a real browser `EventSource` reconnect. Pool budget finding: one pooled connection per poller tick plus one dedicated non-pool LISTEN connection per API process |
| TASK-12 | SPK-07 provider availability and actual token accounting | L1 | TASK-08 | `ci-eval` | BLOCKED until the key exists. Calibration harness `scripts/eval/token_calibration` writes `docs/evidence/token-calibration.md`; without a key it exits 2 with status BLOCKED and records no figure |
| TASK-13 | SPK-08 stack footprint on a hosted runner | L1 | TASK-16 | `ci-integration` measurements | IN_PROGRESS. footprint measured in `ci-integration` (efbd1ef artifacts); 75b5f9e artifacts not yet read into RESOURCE_MEASUREMENTS.md |
| TASK-14 | Backend scaffold: `uv`, layout, import-linter contracts, ruff, mypy | L1 | none | `ci-fast` backend | VERIFIED for scaffold: ruff, mypy strict, 7 import-linter contracts, 8 architecture and unit tests, [run](https://github.com/mahesh-mettireddy/relayforge/actions/runs/46804988969). The contracts analyse little code so far |
| TASK-15 | Gateway scaffold (Node, token verification, schema, no tools) | L1 | none | `ci-fast` gateway | VERIFIED for scaffold: typecheck, build, 13 tests (auth, strict schema, typed MODEL_UNAVAILABLE, 501 with key but no provider code), [run](https://github.com/mahesh-mettireddy/relayforge/actions/runs/46804988969). Pi provider call is TASK-08 |
| TASK-16 | Compose skeleton: networks, egress proxy, secrets, profiles, health | L1 | TASK-14, TASK-15 | `ci-integration` | IN_PROGRESS. `ci-integration` `compose-config` job green on b1a6a9b (all profiles render, network and secret invariants, image build), [run](https://github.com/mahesh-mettireddy/relayforge/actions/runs/46813723277). The `integration` job was skipped, so runtime health of the stack is NOT verified. Exit test not met |

### W2 L1 Shadow

| ID | Task | Tier | Depends | Exit test | Status |
|---|---|---|---|---|---|
| TASK-17 | Domain model and ports (pure Python) | L1 | TASK-05, TASK-14 | `ci-fast` (T01) | VERIFIED for the domain model, state machines, canonical hashing and ports: `ci-fast` green on 21a1866 (backend 406 passed, ruff, mypy strict on 38 files, 7 import-linter contracts kept, gateway 60 passed), [run](https://github.com/mahesh-mettireddy/relayforge/actions/runs/46813123855). Per-port contract test suites (PORT-22) are not part of this result |
| TASK-18 | Migrations, roles, grants, RLS from DATA_MODEL | L1 | TASK-02, TASK-17 | `ci-security` (T06) | NOT_STARTED |
| TASK-19 | Identity: Dex, JWKS validation, session, CSRF | L1 | TASK-16, TASK-18 | `ci-security` (T22) | NOT_STARTED |
| TASK-20 | API: admission, idempotency, runs, commands, SSE | L1 | TASK-18, TASK-19, TASK-31 | `ci-integration` (T11, T20) | NOT_STARTED |
| TASK-21 | Outbox relay and reconciliation workflows | L1 | TASK-07, TASK-18 | `ci-reliability` (T15) | NOT_STARTED |
| TASK-22 | Forge registry, SQL, file, REST, MCP read adapters, SecretResolver | L1 | TASK-10, TASK-18, TASK-31, TASK-24 | `ci-security` (T21) | NOT_STARTED |
| TASK-23 | Connector validation workflow and SHADOW_READY | L1 | TASK-21, TASK-22 | `ci-integration` | NOT_STARTED |
| TASK-24 | Privacy filter (Presidio) and canary suite | L1 | TASK-09 | `ci-security` (T08) | NOT_STARTED |
| TASK-25 | Context engine and planner activity | L1 | TASK-17, TASK-24, TASK-31 | `ci-integration` | NOT_STARTED |
| TASK-26 | Pi gateway proposal path and typed `MODEL_UNAVAILABLE` | L1 | TASK-08, TASK-15 | `ci-integration` (T04, T19) | IN_PROGRESS. Proposal path, typed failures, token reservation before the call and stale rejection before send are implemented; the real gateway without a key fails a RunWorkflow run with MODEL_UNAVAILABLE in `tests/integration/context` locally. `ci-integration` has not run it yet |
| TASK-27 | `compute.match_records` and the deterministic shadow comparison against the baseline (no model call) | L1 | TASK-22, TASK-25, TASK-31 | `ci-integration` (T03, T16) | NOT_STARTED |
| TASK-55 | AI-assisted shadow workflow: Pi explains the verified unmatched set and proposes the next capability. Needs the real Pi integration and a provider key | L1 | TASK-26, TASK-08, TASK-27, TASK-25 | `ci-eval` (live) else BLOCKED | BLOCKED until the key exists for the live part. The provider-independent activity `shadow.explain_unmatched` is implemented: verified unmatched set only, privacy filtered, advisory record, MODEL_UNAVAILABLE without a key |
| TASK-28 | Evidence engine, evaluation runs and grading | L1 | TASK-27 | `ci-integration` (T23). AI-run evaluation is added by TASK-55 | NOT_STARTED |
| TASK-29 | Frontend shell, generated client, auth, read views for the 13 menus | L1 | TASK-58, TASK-20 | `ci-fast` frontend, `ci-browser` | NOT_STARTED |
| TASK-58 | Frontend design system, app shell, theme, typed API client generated from the verified contract, isolated test fixtures (dev only) | L1 | TASK-05 | `ci-fast` frontend, `ci-browser` | IN_PROGRESS. Design system, app shell with 13 menu routes, theme and typed client pipeline built: `ci-fast` frontend 56 tests passed on 2fb2f3e, [run](https://github.com/mahesh-mettireddy/relayforge/actions/runs/46812647587); `ci-browser` shell job 29 Playwright tests passed, e2e job skipped, [run](https://github.com/mahesh-mettireddy/relayforge/actions/runs/46812647678). Binding the client to the verified OpenAPI is pending. On the integrated head 0d9e982 the `ci-browser` e2e job failed at `docker compose up` (missing Dex config bind source), [run](https://github.com/mahesh-mettireddy/relayforge/actions/runs/46814019388). Exit test not met |
| TASK-57 | Context Inspector (minimum functional, L1): composition, source provenance, dependency revisions, token budget allocation, estimated and actual usage, compaction and retrieval decisions, sanitization counters, stale-context invalidation. Real data only | L1 | TASK-25, TASK-29, TASK-20 | `ci-browser` (T27) | NOT_STARTED |
| TASK-30 | Example environment (synthetic data, ticket service, MCP server, baseline script) | L1 | TASK-16 | `ci-integration` | NOT_STARTED |

### W3 L2 Governed write

| ID | Task | Tier | Depends | Exit test | Status |
|---|---|---|---|---|---|
| TASK-31 | Policy evaluator: deterministic, default deny, hard deny wins. Covers read capabilities from L1 (identity, tenant scope, capability, destination, data class). Property tests | L1 | TASK-17 | `ci-fast` (T07, T09) | NOT_STARTED |
| TASK-32 | Approval store and canonical action hash | L2 | TASK-31, TASK-18 | `ci-security` (T09, T10) | NOT_STARTED |
| TASK-33 | Run workflow core: statuses, safe boundaries, `apply_pending_commands`, budgets, pause and cancel, read-only steps | L1 | TASK-21, TASK-25 | `ci-reliability` (T05, T14) | NOT_STARTED |
| TASK-53 | Run workflow L2 extensions: AWAITING_APPROVAL, dispatch states, NEEDS_RECONCILIATION paths | L2 | TASK-33, TASK-34 | `ci-reliability` (T05, T12, T14) | NOT_STARTED |
| TASK-34 | Executor: intent, DSP-03 claim, fencing, receipts, audit | L2 | TASK-32, TASK-33 | `ci-reliability` (T12, T13) | NOT_STARTED |
| TASK-35 | Verifier and reconciliation (lookup, quarantine, attestation rules) | L2 | TASK-34 | `ci-reliability` (T12) | NOT_STARTED |
| TASK-36 | Write adapter for the ticket service (idempotent) | L2 | TASK-22, TASK-34 | `ci-integration` | NOT_STARTED |
| TASK-37 | Activation, invalidation, revocation | L2 | TASK-28, TASK-32 | `ci-integration` (T17) | NOT_STARTED |
| TASK-38 | Approval Inbox and Mission Control UI | L2 | TASK-29, TASK-32 | `ci-browser` (T27) | NOT_STARTED |
| TASK-39 | Chaos suite: worker kill, relay crash, concurrent approval, stale approval | L2 | TASK-34 | `ci-reliability` | IN_PROGRESS. chaos suite (worker and relay SIGKILL, interrupted dispatch) green in `ci-reliability` run 47407572869 on 75b5f9e; concurrent and stale approval cases not shown on the L2 path; no status_overrides row |
| TASK-40 | Audit before and after dispatch, audit failure blocks write | L2 | TASK-34 | `ci-security` (T22) | NOT_STARTED |
| TASK-41 | Write-capability registration gate in CI (ADR-22 list) | L2 | TASK-39, TASK-40 | `ci-release` | NOT_STARTED |
| TASK-42 | Independent review of security-sensitive modules | L2 | TASK-31..40 | REVIEWS.md | BLOCKED (no independent reviewer available) |

### W4 L3 Breadth and release

| ID | Task | Tier | Depends | Exit test | Status |
|---|---|---|---|---|---|
| TASK-43 | Remaining menu slices (Workflow Studio, Governance, Evaluation Lab, Operations, Settings, Agent Profiles, Documentation). Context Inspector is TASK-57 in L1 | L3 | TASK-29, TASK-37 | `ci-browser` | NOT_STARTED |
| TASK-44 | MCP read-only capability in the demo profile | L3 | TASK-10, TASK-22 | `ci-integration` | NOT_STARTED |
| TASK-45 | Observability: OpenTelemetry, degraded-telemetry signal (T22) | L3 | TASK-20 | `ci-security` | IN_PROGRESS. telemetry code and tests exist and `ci-security` is green on 75b5f9e (run 47407572808); no status_overrides row |
| TASK-46 | Retention, export, deletion jobs | L3 | TASK-18 | `ci-integration` (T25) | NOT_STARTED |
| TASK-47 | Backup and restore drill | L3 | TASK-46 | `ci-reliability` (T25) | NOT_STARTED |
| TASK-48 | Load and resource measurements | L3 | TASK-39 | `ci-reliability` (T24) | IN_PROGRESS. T24 admission, run-throughput and stream tests green in `ci-reliability` run 47407572869 on 75b5f9e; one host, no inference; no status_overrides row |
| TASK-49 | Clean-clone build, SBOM, licence and secret scans (T28) | L3 | TASK-41 | `ci-security` | NOT_STARTED |
| TASK-50 | Runbooks and deployment guide | L3 | TASK-47 | `ci-fast` docs | NOT_STARTED |
| TASK-51 | Final release verification (gate G3) | L3 | TASK-06, TASK-27, TASK-28, TASK-29, TASK-37, TASK-38, TASK-39, TASK-40, TASK-41, TASK-42, TASK-43, TASK-44, TASK-45, TASK-46, TASK-47, TASK-48, TASK-49, TASK-50, TASK-53, TASK-55, TASK-56, TASK-57 | `ci-release` | NOT_STARTED |
| TASK-52 | Demo walkthrough and honest limitations record | L3 | TASK-51 | owner review | NOT_STARTED |

## 4. Checkpoints

1. A2 closes only at TASK-56: T06 green on the production migrations (TASK-18) and the independent review recorded in REVIEWS.md. A green spike (TASK-02) is design evidence and never closes A2.
2. After TASK-05: contract freeze announced in `docs/reviews/STATUS.md`.
3. After TASK-27: first demonstrable path, Connect then Shadow with no write (L1).
4. After TASK-41: the write capability may be registered only if T09, T12, T13, T14, T16, T17 and T22 are VERIFIED.
5. TASK-51: `ci-release` requires every stage job to have succeeded on the exact commit.

## 5. Open items

- Independent reviewers are not available in the current Kiro session. TASK-04 and TASK-42 are BLOCKED and are not reported as done. Reviews can be run by a fresh Kiro session using the egm-review skills.
- The model-provider key does not exist. TASK-08 and TASK-12 stay BLOCKED until the owner adds `RELAYFORGE_MODEL_API_KEY` to the `model-eval` environment.
