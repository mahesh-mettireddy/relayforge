# CI integration patch for the release gate (TASK-49)

Audience: the owner of `.github/workflows` and `docs/evidence/release_policy.json`. The workflow hunks were applied by FEAT-002 (see [RELEASE_GATE_EVIDENCE.md](RELEASE_GATE_EVIDENCE.md)). The patch
is [ci-integration.patch](ci-integration.patch). Check it with `git apply --check docs/operations/ci-integration.patch`
(verified to apply cleanly to `feat/operational-readiness` when written). Integrated verification is PENDING until a
real GitHub Actions run on the merged commit passes `ci-release`.

## Review of the existing gate

Reviewed files: `docs/evidence/release_policy.json`, `scripts/ci/release_gate.py`, `scripts/ci/verify_release_gate.py`,
and the job names in `.github/workflows`. `python scripts/ops/supply_chain/cli.py gate-review` reproduces the
machine-detectable findings.

| Area | Finding | Effect |
|---|---|---|
| Exact commit binding | Runs are listed with `head_sha=<SHA>`, so the binding exists. | Sound. |
| Real conclusion | Only `success` counts. `skipped`, `missing`, `neutral`, `stale`, unknown values are not success. | Sound. |
| Run status | The gate takes the newest run named like the workflow and does not require `status=completed`. | A rerun in progress hides an earlier result (fails safe: conclusion is null, so NOT_STARTED). |
| Workflow identity | Workflows are matched by display `name`, not by file path. Any workflow named `ci-security` on the commit would satisfy the stage. | Spoofing needs write access to the repository, but a path check removes the risk. |
| Event | No filter on trigger event. | A `workflow_dispatch` run counts like a `pull_request` run. Acceptable only if intended. |
| Pagination | `per_page=100` with no paging for runs and jobs. | Large workflows or many reruns can drop the relevant run (fails safe). |
| Required tests executed | Only job conclusions are read. A job that succeeds with a suite deselected or never collected passes. | Gap. The extension closes it for `tests/operations`. The same pattern should be applied to security and integration suites. |
| Skipped jobs | `detect` outputs gate most jobs with `if:`. A skipped job is NOT_STARTED and blocks release. | Sound, but a renamed directory silently turns a stage into NOT_STARTED instead of a clear error. |
| Renamed jobs | A renamed job is `missing`, so NOT_STARTED. | Fails safe. `gate-review` also reports policy stages with no matching job. |
| Other-workflow jobs | Jobs come only from the newest run of the same-named workflow. | Sound apart from the name spoofing row above. |
| Artifact integrity | Evidence artifacts are not read, hashed or compared. | Gap. The extension binds JUnit files to the commit and a SHA-256 index. |
| Deferral version | `RELEASE_VERSION` defaults to an empty string and `deferral_ok` compares strings, so an empty `release_version` cell matches an empty variable. Only deferrable stages are affected, and none exist today. | Make `ci-release` fail when `RELEASE_VERSION` is empty before any deferral is evaluated. |
| Policy source | The policy is read from the checked-out commit, so the commit under test can weaken its own gate. | Protect `docs/evidence/release_policy.json` and `scripts/ci/**` with CODEOWNERS review. |
| Audit threshold | `ci-security` runs `npm audit --omit=dev --audit-level=high`. This is a severity threshold, not an ignore list, but it lets moderate findings pass. | Decision for the security owner. `supply_chain/cli.py vuln` fails on any severity and includes dev dependencies. |

## What the patch does

1. `ci-fast.yml`: new job `operations` runs `pytest tests/operations` with `--junitxml`, writes `evidence.json`
   (commit from `GITHUB_SHA`, SHA-256 of the JUnit file) and uploads artifact `operations-evidence`.
2. `release_policy.json`: new mandatory, non-deferrable stage `ci-fast/operations`.
3. `ci-release.yml`: new step downloads `operations-evidence` from the successful `ci-fast` run for the same SHA and runs
   `scripts/ops/release_gate_extension.py` with `docs/operations/mandatory_suites.json`.

The extension fails when the suite is not in the manifest, the JUnit file is absent, its digest differs from the index,
the index commit is not the release commit (a full 40 character SHA is required), fewer than `min_tests` tests ran under
`tests.operations`, any test is skipped, or any test failed or errored. DOCTYPE and ENTITY declarations in the XML are
rejected.

## Notes for the owner

- Postgres-backed operations tests need PostgreSQL binaries. The tests look only at `RF_PG_BIN` or `PATH`, and the
  `pgserver` wheel puts its binaries under `site-packages/pgserver/pginstall/bin`, which is on neither. The patch
  therefore resolves that directory in the job and exports `RF_PG_BIN` before `pytest` (review round A, C-03). Tests
  that skip for lack of PostgreSQL make the extension fail, which is intended: a skipped restore test is not evidence.
  The job has not run in CI. Record the run URL before calling the patch verified. `openssl` ships on the Ubuntu
  runner, so the encrypted round trip runs there for the first time.
- The `gh run list --commit` and `gh run download` calls are REST-backed. Pin `gh` behaviour in the runner image if needed.
- The extension step runs after `verify_release_gate.py`. If the new `ci-fast/operations` stage is NOT_STARTED, the
  existing gate already fails; the extension adds the proof that tests ran.
- Add the same manifest pattern for other suites by appending entries to `mandatory_suites.json` and uploading their
  JUnit files in the same artifact (`ci-security`, `ci-integration` already produce JUnit files).
