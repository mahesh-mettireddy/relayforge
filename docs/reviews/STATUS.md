# Documentation and implementation status (2 Dec 2026)

Updated from the repository and CI results. Scaffold verification is not feature verification.

Gates: G0 documentation baseline, G1 development integration, G2 security promotion, G3 release (docs/TASKS.md section 2.1).
`main` has no commits. Promotion needs G0 and G2. Nothing is promoted yet.

| Item | State |
|---|---|
| Crew workers | NOT AVAILABLE in this session. No tool exists to start subagents, so all work is sequential and no independent review ran. See reviews/REVIEWS.md |
| A2 Blocker (relay cross-tenant read) | OPEN. Design evidence: spike `spk-03-rls` green, 37 passed. Closure needs TASK-56: T06 on the production migrations plus independent review |
| Documentation baseline (G0) | CA-1..CA-4 applied by the author. `check_docs.py`, task-graph validation and traceability checks pass. Independent verification reviews are NOT_STARTED |
| TASK-14 backend scaffold, TASK-15 gateway scaffold | Scaffold verified in CI (run 46804988969). Not feature verification |
| Audit corrections RF-A01..A05, A06/A07, A10 | Implemented on this branch. CI: ci-fast docs, backend and gateway jobs and ci-security secrets and dependency-audit green on commit e4f55c4cad1bf8d4e26ed5d3118b632e01fb550e ([run](https://github.com/mahesh-mettireddy/relayforge/actions/runs/46807033990)). Gateway: 60 tests. Backend: 14 tests. CI scripts: 15 tests |
| Release gate | `release_policy.json` makes every stage mandatory and non-deferrable. Deferral needs a deferrable stage, owner, approval, scope and release version. Unit tests cover failed, skipped, missing, cancelled, blocked and timed-out stages |
| Gateway | Service token: fixed HS256, issuer, authorized subjects, safe-integer times, 60 s cap, canonical encodings, 2048 char cap, key rotation via `kid`, per-process replay cache. Startup configuration validated. Readiness reports credential, integration, availability and model_available separately. No provider call exists, so `model_available` is always false |
| Traceability | 1147 rows, 0 VERIFIED, 5 IN_PROGRESS. Spikes and scaffolds do not satisfy the evidence rules for requirement rows. Every row has a task, tier, test and kind. VERIFIED needs run URL, 40-char commit, job and tests that belong to the requirement |
| Native specs | Task lists are generated from TASKS.md and checked in CI (57 tasks, no cycles) |
| SPK-01, SPK-07 | BLOCKED: no model-provider key in the `model-eval` environment |
| SPK-02, 04, 05, 06 | VERIFIED as spikes only, on the exact feature commits: SPK-02 6 passed on Python 3.11 and 3.12 (ca37ce5, [run](https://github.com/mahesh-mettireddy/relayforge/actions/runs/46812634696)), SPK-04 5 passed (9e873e9, [run](https://github.com/mahesh-mettireddy/relayforge/actions/runs/46813121415)), SPK-05 23 passed (7f93ab3, [run](https://github.com/mahesh-mettireddy/relayforge/actions/runs/46812620315)), SPK-06 11 passed (098b446, [run](https://github.com/mahesh-mettireddy/relayforge/actions/runs/46812641972)). No spike is production code |
| SPK-04 finding | Presidio does not detect emails on non-public suffixes (`.test`, `.internal`), and masking leaves the local part in the output. Measured on a small canary set, reported not asserted. TASK-24 needs a custom recognizer or a decision. Details in `spikes/spk04-presidio/RESULT.md` |
| SPK-08 | NOT_STARTED. Depends on a running Compose stack (TASK-16 runtime health is not verified) |
| TASK-05 OpenAPI, TASK-17 domain | `ci-fast` green: TASK-05 on 38c56d1 ([run](https://github.com/mahesh-mettireddy/relayforge/actions/runs/46813123295)), provisional freeze while TASK-04 is pending. TASK-17 on 21a1866 ([run](https://github.com/mahesh-mettireddy/relayforge/actions/runs/46813123855)), backend 406 passed, 7 import-linter contracts kept |
| TASK-16 Compose | IN_PROGRESS. `compose-config` job green on b1a6a9b ([run](https://github.com/mahesh-mettireddy/relayforge/actions/runs/46813723277)). The `integration` job was skipped, so runtime health is NOT verified |
| Frontend | TASK-58 IN_PROGRESS. `ci-fast` frontend 56 tests green on 2fb2f3e ([run](https://github.com/mahesh-mettireddy/relayforge/actions/runs/46812647587)) and the `ci-browser` shell job 29 Playwright tests green ([run](https://github.com/mahesh-mettireddy/relayforge/actions/runs/46812647678)). Contract binding to the verified OpenAPI is pending. `ci-browser` e2e failed on integrated head 0d9e982 at `docker compose up` ([run](https://github.com/mahesh-mettireddy/relayforge/actions/runs/46814019388)). TASK-57 (Context Inspector, L1) is NOT_STARTED |
| Integrated head 0d9e982 | `ci-fast`, `ci-integration` and `ci-security` green, `ci-browser` failed (above). Earlier runs on intermediate merge commits were cancelled by newer pushes and are not evidence |
