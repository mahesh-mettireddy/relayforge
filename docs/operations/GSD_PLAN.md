# Operational readiness GSD plan

Branch: `feat/operational-readiness` (from `chore/ci-strategy` at 7ef4090).
Scope: TASK-47 backup and restore drill, TASK-49 supply chain checks, TASK-50 runbooks, TASK-48 preparation, deployment and demo readiness, independent reviews.

Write scope for this work: `scripts/ops/`, `tests/operations/`, `docs/operations/`, `docs/runbooks/`, `docs/evidence/operational-readiness/` and new files under `docs/reviews/`. Backend source, frontend, migrations, reasoning-worker, lockfiles, contracts, `deploy/`, `.github/workflows/` and the central review ledger belong to other sessions or reviewers and are not edited here.

## Work packages

Acceptance tests are written first. A package is done only when its tests pass and its evidence file records the real command output.

| Package | Content | Owner | Acceptance tests (written first) | Evidence |
|---|---|---|---|---|
| A. Backup and restore (TASK-47) | `scripts/ops/` backup and restore drill tooling, restore verification of RLS roles, grants and row counts | operations session (this branch) | `tests/operations/` unit tests of the drill script; PostgreSQL-backed drill runs only when native binaries exist, otherwise reports `SKIPPED_NO_POSTGRES` and the item stays NOT verified | `docs/evidence/operational-readiness/` |
| B. Supply chain and release checks (TASK-49 prep) | clean-clone build check, SBOM, licence and secret scan wrappers (T28) | operations session (this branch) | `tests/operations/` tests with fixture inputs; existing `tests/ci` stays green | `docs/evidence/operational-readiness/` |
| C. Runbooks and deployment guide (TASK-50), TASK-48 prep | `docs/runbooks/`, deployment and demo readiness guide, load measurement plan | operations session (this branch) | `python scripts/ci/check_docs.py` reports 0 findings; runbook steps cross-checked against DEPLOYMENT.md requirement IDs | `docs/runbooks/`, `docs/evidence/operational-readiness/` |
| D. Independent review | review records for A to C written by a reviewer who did not author them | independent reviewer, not the author | review file under `docs/reviews/` | `docs/reviews/` |

## Dependency readiness (from docs/TASKS.md)

Status values are copied from `docs/TASKS.md` on this branch. None of these tasks is DONE, so none of the work below can close its task. It can only prepare tooling, tests and documents.

| Task | Needs | TASKS.md status of task | Status of its dependency | Consequence |
|---|---|---|---|---|
| TASK-47 backup and restore drill | TASK-46 | NOT_STARTED | TASK-46 NOT_STARTED (retention PR #23 was merged into the base, the table is not updated; not verified here) | Drill tooling can be built. Drill evidence against the real schema needs TASK-18 migrations and TASK-46. |
| TASK-48 load and resource measurements | TASK-39 | NOT_STARTED | TASK-39 NOT_STARTED | Preparation only (plan, scripts). No measurements can be claimed. |
| TASK-49 clean-clone build, SBOM, licence and secret scans | TASK-41 | NOT_STARTED | TASK-41 NOT_STARTED (needs TASK-39, TASK-40) | Scan wrappers only. Gate wiring is out of scope. |
| TASK-50 runbooks and deployment guide | TASK-47 | NOT_STARTED | TASK-47 NOT_STARTED | Drafts only. Runbooks stay unverified until the drill runs. |
| TASK-56 A2 closure | TASK-18, TASK-04 | NOT_STARTED | TASK-04 BLOCKED (no independent reviewer), TASK-18 NOT_STARTED in the table | Not touched. Independent review rules apply to package D. |

## Ownership of root files

Root `README.md`, `LICENSE` and `NOTICE` do not exist on this branch (`git ls-files` shows none, `git log` on those paths is empty). The files listed by the open PRs #25, #24, #22, #20 and #18 (via `gh api .../pulls/N/files`) include none of them. Their file areas are backend source and lockfiles, `deploy/`, `.github/workflows/`, `scripts/ci`, tests and spikes. This plan does not create them. If package B needs a licence file, it is raised with the orchestrator first.

## Rules

- No evidence is written without a command that produced it. Skipped checks are recorded as skipped.
- Items that depend on unmerged work are marked NOT verified.
- No push and no PR from the implementing session.
