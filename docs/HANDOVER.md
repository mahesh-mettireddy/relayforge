# Engineering handover: RelayForge candidate

Date: 4 December 2026. Every statement is a verified fact with its source unless it is marked **Estimate** or
**Unverified**.

## 1. Readiness

| Target | Verdict | Basis |
|---|---|---|
| Local L1 Shadow demo | **Ready** through `scripts/demo/up.sh` | `ci-integration` job `demo-up` (clean clone, exit 0, idempotent rerun) green on `75b5f9e` (run 47407572763) |
| Hackathon submission | **Ready except owner actions** (section 11) | Submission texts state INCONCLUSIVE demo evaluation, no activation, no live model call (`tests/ci/test_submission_claims.py`) |
| Production release | **NOT ready** | G2 (independent security review of TASK-04, TASK-42, TASK-56) and G3 (TASK-51, every mandatory stage VERIFIED on one commit) are not met (`docs/TASKS.md` section 2.1). `ci-supply-chain` fails on 1 HIGH CVE per backend image (CVE-2026-18140, no upstream fix on 4 December 2026). The write gate (ADR-22) is CLOSED |

## 2. Branch and commits

- Branch `integration/relayforge-candidate`. PR #46 is open into `chore/ci-strategy` (GitHub API, 4 Dec 2026). `main` does not exist (GitHub API returns 404 for the branch).
- Last fully CI-verified commit: `75b5f9e` (all workflows in section 5). Commits after it are documentation, submission text, entrypoint log-level setup and frontend work. They are not covered by the runs below until CI runs on them.
- Final candidate SHA: see the latest comment on PR #46. Check that comment, not this file, for the commit to submit.
- Earlier commits of this round, now covered by the `75b5f9e` runs: `b74c2aa` (GATED registry, flaky retries fail, backdated declarations refused, Round B acceptance tests) and `37dc4d0` (footprint figures, worker concurrency, walkthrough marker, residual trust).

## 3. Changes in this round (Round B re-verification findings)

Source of the findings: [docs/reviews/round-B/V-reverification.md](reviews/round-B/V-reverification.md) (fresh-context Goldfish, reviewed `ea24205`, an earlier commit, verdict NEEDS_CHANGES).

| Finding | Severity | Remediation | Verification evidence |
|---|---|---|---|
| N-01 L1 browser test hidden as GATED by one `gateL2` line | Major | `frontend/e2e/support/tiers.json` is the only registry of GATED specs (file, title, TASK ids). `gateL2` throws for an unregistered test (`frontend/e2e/stack/auth.support.ts`). `liveGuard.ts` fails any GATED mark outside the registry whatever the gate state. `check_playwright_junit.py` matches skips by file and title, and reports unregistered GATED entries | `liveGuard.test.ts` (N-01 cases), `tests/ci/test_stack_gates.py`: every registered TASK id is L2 in `docs/TASKS.md`, every title exists in its file, every `gateL2` call is in a registered test, a registered title in another file is not excused |
| N-02 retried L1 failure counted as a pass | Minor | The guard records `test.outcome() === "flaky"` and fails the run. The JUnit gate fails on any `flaky` manifest entry | `liveGuard.test.ts` "N-02", `test_n02_a_flaky_test_is_a_finding` |
| N-04 missing acceptance tests | Minor | Four tests in `tests/integration/journey/test_deterministic_shadow_journey.py` on real PostgreSQL (scram) and a real Temporal dev server: B1-01 WRITE capability refused at publication (422 `DETERMINISTIC_PLAN_INVALID`) and at run binding (`CAPABILITY_NOT_READ`, no artifact); B1-03 CANCEL while COMPUTE fails on every attempt ends CANCELLED within at most 5 attempts, COMPARE never runs; B1-06 RESTRICTED file input gives RESTRICTED candidate and report; B2-04 synthetic name, phone and email in an undeclared `memo` column are masked by real Presidio while declared exact fields keep values | journey suite 22 passed locally |
| B3-02 backdated threshold declaration accepted | Major (was PARTIALLY_FIXED) | `require_current` takes `dataset_created`. `PgEvalAdmin.create_run` refuses a declaration dated before the dataset's creation time (provenance `created`, else its registration time `eval_datasets.created_at`) or more than 5 minutes (`CLOCK_SKEW`) after now. Fixtures are dated now instead of 2020 | `test_b3_02_*` in `tests/unit/evaluation/test_threshold_declaration.py` and `tests/integration/evaluation/test_declared_thresholds.py` |
| N-05 stale figures | Minor | README and `PROJECT_DESCRIPTION.md` use the CI-attributed figures of `RESOURCE_MEASUREMENTS.md`. That file now states worker concurrency is set by `RELAYFORGE_WORKER_MAX_CONCURRENT_*`. `DEMO_WALKTHROUGH.md:12` no longer points at a removed list | `tests/ci/test_submission_claims.py` compares the figures |
| B2-08 write gate trusts a committed CSV | Major, accepted residual | Not changed: the gate stays closed. Residual trust documented in `docs/SECURITY.md` section 14 and `docs/submission/KNOWN_LIMITATIONS.md` | Documentation only |
| B2-06 `demo` profile mints scoped identities | Major, owner decision | Not changed (owner decision 11a, `docs/operations/OWNER_ACTIONS.md`) | none |
| N-03, N-06, N-07 | Minor, Nit | Not changed in this round | none |

Deviation from the brief: the B3-02 lower bound uses the dataset's provenance `created` when present, and the registration time only otherwise. The committed v2 declaration (2026-12-04T16:20:43Z) predates every database registration of the committed dataset, so a registration-time-only rule would refuse the demo's own declaration. A declaration dated inside the allowed window is still trusted as written (documented residual).

## 4. Existing functionality preserved

Local runs on the final code (`b74c2aa` plus docs), PostgreSQL 16 via pgserver with scram-sha-256, Temporal `start_local`:

| Check | Result |
|---|---|
| `ruff check`, `mypy`, `lint-imports` | clean; 246 files; 8 contracts kept |
| `pytest tests/unit` | 1083 passed |
| `pytest tests/integration/journey` | 22 passed (18 previous plus 4 new) |
| `pytest tests/integration/api` | 135 passed |
| `pytest tests/integration/evaluation` | 23 passed, 1 skipped (`test_real_measured_run`, needs `RELAYFORGE_EVAL_MEASUREMENTS_DIR`) |
| `pytest tests/integration/activation` | 35 passed |
| `pytest tests/security/provisioning` | 58 passed |
| frontend `npm run lint`, `npm run typecheck`, `CI=1 vitest run` | clean, clean, 39 files 462 tests passed |
| `python -m unittest discover -s tests/ci` | 346 tests OK, 2 skipped |
| `scripts/ci/check_docs.py` | 0 findings |
| gitleaks on the new commits | no leaks |

Not run locally: Playwright against the live stack, Docker image builds, the full `ci-reliability` and `ci-security` suites. They run in CI after push.

## 5. CI and security gates on `75b5f9e`

Source: workflow runs on `integration/relayforge-candidate`, read by the conductor on 4 December 2026.

| Workflow | Run id | Result |
|---|---|---|
| ci-fast | 47407572751 | success |
| ci-integration (includes `demo-up` on a clean clone with exit 0 and an idempotent rerun, and `footprint`) | 47407572763 | success |
| ci-browser | 47407572783 | success |
| ci-security | 47407572808 | success |
| ci-reliability (includes chaos) | 47407572869 | success |
| ci-oci-arm64 | 47407572795 | success |
| ci-t06 | 47407572950 | success |
| spk-03-rls | 47407572736 | success |
| ci-supply-chain | 47407572784 | **failure**: `images` api and worker, 1 HIGH each (CVE-2026-18140, `aws-smithy-json` 0.62.3 in the temporalio 1.37.0 bridge, no upstream fix). Caddy, frontend and gateway images pass |
| GitGuardian | external | neutral (owner action 6) |

Browser results of ci-browser run 47407572783: a11y 20/20, config 5 passed plus 1 GATED L2, journey 1/1, runs 9 passed plus 6 GATED L2, session-lifecycle 5/5, session 1/1. The 7 GATED specs are exactly the 7 entries of `frontend/e2e/support/tiers.json`.

Temporal recheck on 4 December 2026: temporalio 1.37.0 (uploaded 24 November 2026) is still the newest release on PyPI. `temporalio/sdk-python` `main` (2a3e221) pins `sdk-core` at sdk-rust c9a730c (3 December 2026), whose `Cargo.lock` lists `aws-smithy-json` 0.62.3. No release carries 0.62.7 or later. Details: `docs/operations/IMAGE_VULNERABILITY_REMEDIATION.md`.

Licence: `LICENSE` (Apache-2.0) is on the candidate branch. GitHub reports no licence for the repository because the default branch `chore/ci-strategy` has no `LICENSE` file (owner action 13).

## 6. Evaluation and Gemini

- Thresholds v2 declared 2026-12-04T16:20:43Z (`evals/financial-reconciliation/thresholds.v2.declaration.json`).
- Measured run on a disposable database at commit `c50661a` (`docs/evidence/eval-measurements-v2/evaluation-results.json`): dev verdict PASS, 17 cases, 13 pass, 4 inconclusive, 0 fail; holdout verdict PASS, 15 cases, 10 pass, 5 inconclusive, 0 fail. External gates measured from the committed JUnit files.
- Demo evaluation: INCONCLUSIVE, because no measurement directory is mounted. Activation refused with `NO_INDEPENDENT_REVIEWER`.
- Gemini: gateway and provider adapter implemented (`reasoning-worker/src/provider.ts`, `docs/runbooks/MODEL_PROVIDER.md`); key held in the `model-eval` environment. **Live inference not executed.** Exact dispatch command, approval step and expected evidence: [docs/operations/GEMINI_PROBE.md](operations/GEMINI_PROBE.md).

## 7. Goldfish (independent) reviews

| Round | Result | Record |
|---|---|---|
| Round A verification (V1, V2, V3) | FAIL, FAIL, FAIL; resolved by the author, not re-verified | `docs/reviews/round-A-verification/RESOLUTION.md` |
| Round B (B1 runtime, B2 security and privacy, B3 evaluation and deployment) | findings resolved | `docs/reviews/round-B/B*.md`, `RESOLUTION-*.md` |
| Round B re-verification of `ea24205` | NEEDS_CHANGES: 23 of 26 VERIFIED_FIXED, 3 PARTIALLY_FIXED, new N-01..N-07 | `docs/reviews/round-B/V-reverification.md` |
| After this round | N-01, N-02, N-04, N-05, B3-02 fixed in code or docs and the CI above is green on `75b5f9e`: **pending independent re-verification**. B2-06 and B2-08 open by owner decision | section 3 |

A fresh-context re-verification of the new HEAD is required before any of these can be called VERIFIED.

## 8. Resource measurements

Source: `docs/operations/RESOURCE_MEASUREMENTS.md`, CI artifacts of commit `efbd1ef` (runs 47345552151, 47345552388) and `d7a9c8e` (run 47344421100). GitHub-hosted runner, 4 vCPU, about 15 GiB, 13 long-running containers, synthetic data.

| Measure | Before | After |
|---|---|---|
| Idle memory, sum of per-container peaks | 635.8 to 637.0 MiB | not measured |
| Active memory, authenticated Shadow journey | 655.7 MiB (698.0 MiB on `d7a9c8e`) | not measured |
| Highest CPU peak of one container | 10.57 % of one core (gateway) | not measured |
| Startup to healthy | 42.5 to 43.5 s, image build 119.6 s | not measured |
| Image sizes, unique total | 3276 MiB (A), 3366 MiB (B) | not measured |
| Configured memory limits, long-running | 3776 MiB | unchanged |

The "After" column stays empty. `ci-integration` (47407572763) and `ci-oci-arm64` (47407572795) ran green on `75b5f9e` and uploaded footprint artifacts, but their figures were not downloaded or read into `RESOURCE_MEASUREMENTS.md` (artifact download needs an authenticated GitHub session, which this workstream does not have). The Before figures stay the only published ones. Runs differ by about 42 MiB, so a smaller change is not a finding.

## 9. Minimum hosting

- **Recommended: 2 vCPU, 4 GiB RAM, 20 GiB disk, Linux with Docker Compose.** Basis: limits sum to 3776 MiB, measured peak use is 656 to 698 MiB, one container peaks at about 0.1 core. **Estimate**: the 2 vCPU and 20 GiB disk figures are not measured on such a host (image total 3.3 GiB plus volumes).
- Oracle Cloud A1 ARM64 path: `scripts/deploy/oci/bootstrap.sh` (owner-operated, private L1 demo), checked by `ci-oci-arm64` (green on `75b5f9e`, run 47407572795). Operations: `docs/runbooks/OCI_MOBILE_OPERATIONS.md`.
- Only Caddy publishes a port (`127.0.0.1:8080` by default). On a remote host use `ssh -L 8080:127.0.0.1:8080 user@host`.

## 10. Demo workflow, environment and commands

Commands, from the repository root:

```
scripts/demo/up.sh           # build, start, migrate, provision, start the Shadow run; prints URL and users
scripts/demo/check.sh        # health checks and a real operator login (GET /v1/me)
scripts/demo/down.sh         # stop, keep data
scripts/demo/reset.sh --yes  # delete demo data and secrets (irreversible)
docker compose --profile backup run --rm backup --quiesce-attested   # with the install's Compose files and SECRETS_DIR (.demo/runtime.env)
```

Access: `http://localhost:8080`. Passwords are only in `.demo/demo-users.txt` (mode 0600). Walkthrough: `docs/submission/DEMO_WALKTHROUGH.md`. Exit code 3 from `up.sh` means a provisioning step reported `NOT_AVAILABLE`.

Environment variable names (no values; `up.sh` generates secrets under `.demo/`):

- `deploy/demo/.env.example`: `DEMO_BIND`, `DEMO_PUBLIC_URL`, `DEMO_WORKSPACE`, `DEMO_EMAIL_DOMAIN`, `DEMO_WAIT_TIMEOUT`, `DEMO_MAX_CONCURRENT_RUNS`, `DEMO_WORKER_MAX_CONCURRENT_ACTIVITIES`, `DEMO_WORKER_MAX_CONCURRENT_WORKFLOW_TASKS`, `DEMO_API_POOL_MIN`, `DEMO_API_POOL_MAX`, `DEMO_API_POOL_TIMEOUT_SECONDS`, `DEMO_SSE_MAX_STREAMS_PER_PRINCIPAL`, `DEMO_SSE_MAX_STREAMS_PER_TENANT`.
- Compose (`deploy/compose/compose.yml`, `examples/compose.demo.yml`): `SECRETS_DIR`, `CADDY_BIND`, `DEX_ISSUER`, `RF_OIDC_REDIRECT_URI`, `RF_ALLOWED_ORIGINS`, `RF_API_POOL_MIN`, `RF_API_POOL_MAX`, `RF_API_POOL_TIMEOUT_SECONDS`, `RF_SSE_MAX_STREAMS_PER_PRINCIPAL`, `RF_SSE_MAX_STREAMS_PER_TENANT`, `RELAYFORGE_RELEASE_PROFILE`, `RELAYFORGE_APP_VERSION`, `RELAYFORGE_ACTIVATION_SWEEP_TENANTS`, `RELAYFORGE_WORKER_MAX_CONCURRENT_ACTIVITIES`, `RELAYFORGE_WORKER_MAX_CONCURRENT_WORKFLOW_TASKS`, `RELAYFORGE_DEMO_EXPORTS`, `GATEWAY_ALLOWED_SUBJECTS`, `EXAMPLE_RESTART`, `BACKUP_RETENTION_DAYS`.
- Live model only (not in the demo): `RELAYFORGE_MODEL_API_KEY`, a GitHub secret of the `model-eval` environment.

## 11. Remaining blockers and owner actions

Blockers for production: G2 independent reviews (TASK-04, TASK-42, TASK-56); G3 (TASK-51); the supply-chain HIGH CVE; write gate closed by design (L2 not released).

Owner actions (`docs/operations/OWNER_ACTIONS.md` item numbers where they exist):

1. Approve and dispatch the Gemini probe (`gemini-probe.yml`) on the reviewed SHA (item 1).
2. Record an independent dataset reviewer so activation can pass EVAL-04 (`NO_INDEPENDENT_REVIEWER`).
3. Decide item 11a: whether `demo` may hold scoped publisher, evaluator and activator identities (B2-06).
4. Resolve the GitGuardian incidents as false positives (item 6).
5. Accept a supply-chain threshold exception for CVE-2026-18140 or wait for an upstream temporalio fix (still none on 4 December 2026).
6. Arrange the independent reviews of TASK-04, TASK-42 and TASK-56 for G2.
7. Merge a LICENSE-only pull request into the default branch so GitHub shows the licence (recommended, not done). The full list is [docs/submission/OWNER_ACTIONS.md](submission/OWNER_ACTIONS.md).

## 12. Recommended next step

Confirm the workflows are green on the final HEAD named in the PR #46 comment, then run a fresh-context Goldfish re-verification of N-01, N-02, N-04, N-05 and B3-02. After that, deploy the L1 Shadow demo on a 2 vCPU / 4 GiB host (OCI A1 via `scripts/deploy/oci/bootstrap.sh`) and fill the "After" column of `RESOURCE_MEASUREMENTS.md` from that run.
