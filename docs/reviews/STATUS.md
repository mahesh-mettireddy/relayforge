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
| Traceability | 1147 rows, 0 VERIFIED, 5 IN_PROGRESS. Every row has a task, tier, test and kind. VERIFIED needs run URL, 40-char commit, job and tests that belong to the requirement |
| Native specs | Task lists are generated from TASKS.md and checked in CI (57 tasks, no cycles) |
| SPK-01, SPK-07 | BLOCKED: no model-provider key in the `model-eval` environment |
| SPK-02, 04, 05, 06, 08 | NOT_STARTED |
| Frontend | NOT_STARTED. TASK-58 (design system) and TASK-57 (Context Inspector, L1) are defined |
