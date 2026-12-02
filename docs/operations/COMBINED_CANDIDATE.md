# Combined candidate: merge rehearsal (FEAT-003a)

Throwaway branch `sre/combined-candidate` in the separate worktree `/projects/sandbox/rf-combined`. It is local only and was not pushed. Nothing on `feat/operational-readiness` was merged into it.

Base: `origin/chore/ci-strategy` at `b690bdd5cfb8bf9aeb4d2326f60cf015ea62bf92`. Each PR head was fetched with `git fetch origin pull/N/head:pr-N` and merged with `--no-ff`, one at a time, in the order below. A conflicting merge was aborted, so no conflict was resolved silently and no conflict markers were committed.

## Merge sequence

| Order | PR | Head | Result | Merge commit |
|---|---|---|---|---|
| 1 | #28 | `40a193c` | clean | `ac89fef` |
| 2 | #29 | `9ddfaf9` | clean | `0b75a66` |
| 3 | #34 | `66eb287` | **conflict, not merged** | none |
| 4 | #35 | `7e0e63a` | clean | `5c112f8` |
| 5 | #36 | `6901915` | clean | `e245d97` |
| 6 | #37 | `dd44973` | clean | `3af668f` (tip, `3af668f6669a088080803e9346e3d76b56d401b4`) |

#34 was retried on the final tip and conflicts the same way, so the cause is not order dependent: it conflicts with the base plus #29 (see below).

## Conflict: PR #34

File list (one file, add/add in the same region):

- `.github/workflows/ci-integration.yml`

Cause: #34 (TASK-44, MCP demo) adds a new job `mcp-demo` after the job that precedes `shadow`. The base already has a job `shadow` (TASK-27) at the same position. Both sides append a whole job at the same anchor, and git cannot interleave them. The other seven files of #34 (`backend/src/relayforge/forge/mcp/{__init__,capability,pin}.py`, `examples/scripts/pin_mcp_descriptor.py`, the demo rates JSON, `tests/integration/mcp/*`) merged without overlap. None of the conflicting content is backend, migration or grant code.

Resolution proposal (not applied, owner of #34 or the CI owner applies it): keep both jobs in full. Place `shadow` first, then `mcp-demo`, each with its own steps, junit file and artifact name (`shadow-junit.xml` and `mcp-demo-junit.xml` are already distinct). Do not merge the two `steps:` lists. After the resolution, `tests/ci/test_workflow_policy.py` requires every job to be listed in `docs/evidence/release_policy.json`, so `mcp-demo` must be added there (see the failures below).

## Checks on the combined tip (`3af668f`, without #34)

`python3 -m pytest tests/ci tests/operations -q`: 326 passed, 10 skipped, 2 failed.

| Failure | Cause | Proposal |
|---|---|---|
| `tests/ci/test_workflow_policy.py::WorkflowPolicy::test_no_job_outside_policy`: job `ci-reliability/dispatch` is not in the release policy | #36 adds a workflow job that `docs/evidence/release_policy.json` does not list | Add the job to the policy (SRE file) in the same change as #36, or in the combining commit |
| `tests/operations/test_backup_guards.py::test_alembic_chain_of_this_repo`: asserts the last revision is `0003_rls_roles_grants`, now `0004_hardening` | #35 adds migration 0004 | Update the expectation in `tests/operations` (SRE-owned) to follow the chain head. The migration itself is the principal engineer's and was not touched |

Other overlap checks:

- Migration chain after #35 is linear: `0001_tables`, `0002_integrity`, `0003_rls_roles_grants`, `0004_hardening`. No second 0004 exists among the six heads.
- #35 adds `backend/migrations/sql/backup_grants.sql`. Grants and migrations belong to the principal engineer. Any follow-up goes in `INTEGRATION_FINDINGS.md`, not in the combining commit.
- #37 touches `infrastructure/identity/config.py` and entrypoints. #35 and #36 touch retention and dispatch. No file overlap was reported by git.
- Compose, Docker build and browser tests were not run: no container runtime exists in the sandbox.

## Not covered

`feat/operational-readiness` (`14a5acf`, frontend image and stack gates) was not part of this sequence. It also edits `.github/workflows/ci-integration.yml` and `docs/evidence/release_policy.json`, so a later merge of it with #34 or #36 needs its own rehearsal.
