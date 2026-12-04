# How Kiro was used

This write-up describes files that are in the repository and work that left a record in it. It makes no claim
about usage that has no artifact.

## From one handoff to native Kiro specs

The project started from a single specification, [docs/handoff/RelayForge_Kiro_Handoff.md](../handoff/RelayForge_Kiro_Handoff.md).
Kiro derived the requirement and design documents in `docs/` from it (PRD, FRD, SRD, HLD, LLD, data model, API
contracts, security, harness, UI, evaluation, test strategy, deployment, ADRs, traceability) and three native specs,
one per release tier:

| Spec | Scope |
|---|---|
| `.kiro/specs/l1-shadow-workflow/` | Connect, validate, shadow run, evaluate: the no-write path |
| `.kiro/specs/l2-governed-write/` | Exact approvals, the dispatch executor, reconciliation and recovery |
| `.kiro/specs/l3-breadth-release/` | Breadth features and release hardening |

Each has `requirements.md`, `design.md` and `tasks.md`. The task lists are generated from the master task graph in
`docs/TASKS.md` by `scripts/ci/sync_kiro_specs.py`, which also rejects duplicate IDs, dangling dependencies and
cycles. A task box is checked only when its status is VERIFIED with CI evidence, so the specs cannot claim work
that CI has not shown.

## Steering

Five steering files in `.kiro/steering/` link back to the source documents with `#[[file:...]]` references:

| File | Inclusion | What it holds the agents to |
|---|---|---|
| `product-scope.md` | always | What RelayForge is and is not; no silent reduction of a MUST, no weakened permission, no mock behaviour in production code |
| `architecture-boundaries.md` | always | The hexagonal import direction (also enforced in CI by import-linter), Temporal owns control flow, PostgreSQL owns state, deterministic workflow code, no demo branches in production code |
| `security-invariants.md` | always | The runtime invariants INV-01 to INV-20; never commit secrets or real data, never weaken a failing test, never claim exactly-once execution or complete PII protection |
| `testing-and-evidence.md` | auto (when testing or reporting) | Fakes only through ports in test code, oracles from requirements, passed, failed and skipped reported separately, unmeasured values written as unknown |
| `ui-quality.md` | when frontend files match | Every control calls a real API, unknown shown apart from zero, WCAG 2.2 AA, no optimistic success for approvals or activations |

## Hooks

`.kiro/hooks/relayforge-quality-gates.json` defines five hooks. Four run commands after a file is saved: unit and
architecture tests when migrations, API or domain code change; the same suites when a Forge adapter changes;
property tests when policy, approval or state-machine code changes; and the frontend typecheck when TypeScript
changes. The fifth runs at the end of an agent turn and asks the agent to check the changed files for secrets or
personal data.

## Independent reviews

The design documents went through Elephant-Goldfish reviews (protocol vendored under `.kiro/egm/upstream/`,
Apache-2.0): fresh-context reviewer sessions that saw only the target documents, the handoff and their persona,
never the authoring conversation. Rounds, findings and resolutions are recorded in `docs/reviews/`.

### What the reviews found

Round A (design documents) and Round B (running code) each used three fresh-context reviewers. Round B reviewed the
runtime, the security and privacy controls, and the evaluation and deployment. A re-verification of commit `ea24205`
confirmed 23 of 26 findings fixed and reported 3 only partly fixed plus 7 new ones (N-01 to N-07). Examples fixed
afterwards: a browser test that could hide behind a one-line gate, a retried failure counted as a pass, and a threshold
declaration that could be backdated. Records: `docs/reviews/round-B/` and `docs/reviews/round-A-verification/`.
The latest fixes are **pending independent re-verification**, and the independent security review for gate G2
(TASK-04, TASK-42, TASK-56) has not been performed.

## Agents working in parallel

Implementation ran as several Kiro agents on separate branches and worktrees, each with exclusive ownership of a
set of paths, and an orchestrating agent that integrated their branches into the candidate. For example, the
chaos and performance suites, the image remediation, the demo deployment scripts and this submission package were
one agent's assignment, while other agents owned the worker workflows and the provisioning and evaluation code.
Requests between workstreams are recorded in `docs/interface-requests/`. Heavy verification (Docker image builds,
the Compose stack, browser tests) ran in GitHub Actions, and failures there were fixed from the downloaded CI
evidence, for example the Trivy reports behind
[IMAGE_VULNERABILITY_REMEDIATION.md](../operations/IMAGE_VULNERABILITY_REMEDIATION.md).

## What Kiro was not used for

Kiro agents are development-time tools only. RelayForge's own runtime has no dependency on Kiro: its workflows run
on Temporal, and its model calls go through the project's own gateway.
