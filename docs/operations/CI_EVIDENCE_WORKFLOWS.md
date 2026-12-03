# CI evidence workflows: production-path T06 and supply chain

On candidate `effee54`, production-path T06 passed and the supply-chain workflow failed its API, worker, and Caddy
image checks. These are historical results. Verify both workflows against the intended release SHA.

## What executes where

| Check | Where it executes | Local pre-check |
|---|---|---|
| T06 on postgres:16.6-bookworm initialised by `deploy/postgres/01-roles.sh`, real Alembic revisions, fresh init and upgrade from 0002 | `.github/workflows/ci-t06.yml` job `production-roles` (needs Docker) | `tests/operations/test_t06_prod_workflow.py` checks the wiring and the expected test count |
| Backup and restore round trip on a native cluster, no skips | `ci-t06` (pgserver binaries) and `ci-fast/operations` | `tests/operations/test_backup_restore_pg.py` (skips without PostgreSQL binaries) |
| Clean-clone build of api, worker, frontend, caddy, gateway | `ci-supply-chain` job `images` (matrix, needs Docker) | Dockerfile structure tests in `tests/ci` |
| Image content verification (no tests, docs, secrets, dev dependencies; spaCy model only in worker) | `ci-supply-chain/images`, `scripts/ci/verify_image_content.py` | `tests/ci/test_supply_chain_workflow.py` runs `check_names` on synthetic file lists |
| Trivy DB download once, shared with the image scans, DB timestamps recorded | `ci-supply-chain/trivy-db` | `tests/ci/test_supply_chain_workflow.py::TrivyDb` |
| Trivy image scan, Syft CycloneDX SBOM, image digest | `ci-supply-chain/images` | report parser tests only |
| pip-audit on the locked production set | `ci-supply-chain/python-audit` | report parser tests only |
| `npm audit --omit=dev` for frontend and reasoning-worker | `ci-supply-chain/npm-audit` | report parser tests only |
| gitleaks, full history | `ci-supply-chain/secrets` (`ci-security/secrets` stays the gate) | none |
| Licence report (NOTICES) and lockfile SBOMs | `ci-supply-chain/licences` | `scripts/ops/supply_chain/cli.py notices` |
| Evidence bundle completeness, image IDs and shared Trivy metadata | `ci-supply-chain/evidence`, `scripts/ci/verify_supply_chain_evidence.py` | synthetic bundle checks and local by-ID scanner samples |

The `relay` service runs the `relayforge-api` image, so the api job checks the `api` and `relay` content rules.

## How a tool that did not run fails the job

Scanners run with their own exit code set aside, then `scripts/ci/verify_scan_report.py` reads the report file:
exit 0 means the tool ran and found no gated findings, 1 means gated findings, and 2 means no usable report
(missing, empty, wrong shape, no operating system detected, or fewer packages than a floor). Exit 1 and 2 fail
the job. Trivy's gated package records also appear in job annotations. `scripts/ci/check_junit_executed.py`
does the same for JUnit: missing file, fewer tests than the minimum, any skip, any failure. There is no ignore file or
`continue-on-error`. The Trivy report keeps every severity; the gate (`--fail-on CRITICAL,HIGH`, env `TRIVY_FAIL_ON`)
fails on CRITICAL and HIGH findings, fixed or unfixed. Other scanners count every finding. Every job uploads its
evidence with `if: always()` and `if-no-files-found: error`, and the `evidence` job runs with `if: always()` and fails
when any needed job did not succeed.

## T06 properties asserted on both databases (fresh at head, and upgraded from 0002 with data present)

Runtime roles are not superuser, not BYPASSRLS, own nothing. Only `rf_backup` has BYPASSRLS without superuser. FORCE
RLS on every tenant table. Cross-tenant reads and updates affect zero rows, and no tenant context gives zero rows.
`rf_relay` can touch only `alembic_version`, `commands`, `outbox`, `reconciliations`, `relay_command_status` and
cannot insert, delete, truncate or table-update anything. `rf_grader` writes only `eval_results` and `eval_runs.summary`.
No runtime role holds a sequence privilege. `rf_backup` can read every table and write none. Credentials: the static
test confirms the `pg_backup` secret is mounted only into the postgres service, not api, relay, worker, gateway, migrate,
caddy or frontend.

PENDING on PR #35 (revision 0004, `backup_grants.sql`): `rf_backup` SELECT on sequences and default privileges for
future tables. The live test asserts the current state (sequence SELECT absent without 0004, present with it), appends
the gap to `t06-prod-evidence/t06-prod-pending.json`, and flips to a hard requirement once a `0004_*.py` revision exists.

Not reused: `tests/security` (T06 with about 700 tests) stays in `ci-security/tenant-isolation` on postgres:16.9. It
creates its own scratch databases and roles, which would collide with the bootstrap roles in this job.

## Release policy

`ci-t06/production-roles` and the seven `ci-supply-chain` jobs are registered in `docs/evidence/release_policy.json` under
`non_gate_jobs`, so `tests/ci/test_workflow_policy.py::test_no_job_outside_policy` passes. They are not stages and do
not block release. Promote a job to a mandatory stage only after a green run on the candidate commit, and add its JUnit
spec at that time. `ci-supply-chain` produces no JUnit, so a promoted stage would need the evidence bundle checked by
the gate instead.

## Tool pins

| Tool | Version | Pin |
|---|---|---|
| Syft | 1.18.1 | SHA-256 of the release tarball in the workflow env |
| Trivy | 0.70.0 | SHA-256 of the release tarball in the workflow env |
| gitleaks | 8.30.1 | same SHA-256 as `ci-security/secrets` |
| pip-audit | 2.7.3 | `uvx --from pip-audit==2.7.3` |

Trivy 0.58.1, the earlier pin in `scripts/ops/supply_chain/common.py`, is no longer downloadable from the GitHub
releases page (HTTP 404 when checked), so the pin moved to 0.70.0 and its checksum was read from the release's
`trivy_0.70.0_checksums.txt`. Verify the checksum against the upstream release before relying on it.

## Action pin review

All workflows pin actions by commit SHA. Reviewed against the latest releases of each action:

| Action | Before | After | Reason |
|---|---|---|---|
| actions/checkout | v4.2.2 | v4.4.0 | same major, SHA resolved from the upstream tag |
| astral-sh/setup-uv | v6.4.3 | v6.8.0 | same major, SHA resolved from the upstream tag |
| actions/setup-python | v5.6.0 | unchanged | latest v5 |
| actions/setup-node | v4.4.0 | unchanged | latest v4 |
| actions/upload-artifact | v4.6.2 | unchanged | latest v4 |
| actions/download-artifact | n/a | v4.3.0 | new, latest v4, matches upload-artifact v4 |

Newer majors exist (checkout v7, setup-python v7, setup-node v7, upload-artifact v7, download-artifact v8, setup-uv v10).
They were not adopted: artifact v4 and v7 or v8 are not guaranteed to interoperate and a major bump needs a CI run to
confirm. Treat that as a separate change. Bumped pins are unverified until the first Actions run.
