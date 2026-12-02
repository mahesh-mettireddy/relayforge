# Integration findings for the integration owner

Source: the three round A reviews in [docs/reviews/operational-readiness/](../reviews/operational-readiness/) (A architecture, B data and RLS, C feasibility and operations), all of commit `cb19867`. This file lists only findings about files that the operational-readiness session does not own: `backend/`, `backend/migrations/`, `.github/workflows/`, `deploy/`, `scripts/ci/`, `contracts/`, `reasoning-worker/`, `.gitleaks.toml`, `tests/security/`, `docs/evidence/` policy files and the architecture documents. Nothing here was edited. Findings about our own files are in [REVIEW_RESPONSE.md](REVIEW_RESPONSE.md).

Duplicates are merged. A reference such as `B-01 / C-04` means both reviewers found the same defect. Severity is the reviewers' severity, raised only where two reviewers disagreed. "Blocker" below means: needed before the operational-readiness gate can be called met. The reviewers themselves rated no finding "Blocker" on their scale; this file applies the gate meaning stated here.

## A2 stays OPEN

A2 (production tenant isolation proven, TASK-56) stays OPEN. Nothing in this branch closes it, and this file does not. Reviewer B (B-04) lists what closure needs, and none of it is done:

1. A green `ci-security` run recorded for the exact SHA that is released. Not recorded.
2. The independent review recorded in `docs/reviews/REVIEWS.md` and `STATUS.md`. The three review files exist as input. No entry exists, and an entry is the integration owner's decision.
3. The stale rows corrected: TASK-18 and TASK-56 are `NOT_STARTED` in `docs/TASKS.md` while revisions 0001 to 0003 and T06 exist.
4. B-03 resolved, or accepted in writing as a scoped limit of T06 (T06 proves grants and RLS for roles its own fixture builds, not for the Compose bootstrap).
5. B-01 and B-02 fixed, since they sit on the production role model that G2 claims to prove.

T06 passed locally (855 passed, PostgreSQL 16.2, unpinned libraries). That is evidence for the database layer only.

## Blockers

Fix before the operational-readiness gate. Grouped by owner area.

### Backend and migrations

| ID | Finding | Required change | Test to add |
|---|---|---|---|
| B-01 / C-04 | `rf_backup` cannot dump a freshly migrated database: no sequence grant (`permission denied for sequence outbox_ordinal_seq`). Reproduced twice. | Option A or B of [BACKUP_ROLE_AUDIT.md](BACKUP_ROLE_AUDIT.md) in `0003_rls_roles_grants.py` `_apply_grants`. Option B (`pg_read_all_data`, keep `BYPASSRLS`) is the smaller change and covers later tables. | In `tests/security`: run `pg_dump` as `rf_backup` on the migrated database and compare per-tenant counts after restore. Our ops test cannot fail on this without breaking CI, so the failing test belongs to the backend owner. |
| B-02 | The `rf_backup` grant block is skipped silently when the role is missing at migrate time, and later revisions get no default privileges. | `WARNING` in the `ELSE` branch plus `ALTER DEFAULT PRIVILEGES`, or option B. | Create the role after migrating, dump, expect success. |
| B-11 | Erasure removes artifact blobs only, yet the job reports `VERIFIED`. Content tables, outbox, sessions, idempotency keys and Temporal history remain. Nothing sets a tenant to DELETING. | Erasure targets for the content tables (legal hold on `entity_revisions`), the DELETING transition with audit (RET-14), the Temporal procedure (RET-12), and a log line that states the scope. | Integration test that counts rows per content table after an erasure. |
| B-12 | Unset retention days skip a target silently (`plan.py` `if days is None: continue`). Operational and ephemeral classes (outbox, idempotency keys, sessions) have no purge job. | Per-class decision, a visible report for unset classes, purge targets for the operational and ephemeral tables. | Unit test that an unset class is reported. |
| B-09 | SQL adapter tenant binding is undefined (SECURITY.md open question 11). | Decide before the SQL adapter task starts: credential or database per tenant, or a tenant column bound from `TenantContext`. | Two-tenant external database, crafted parameter, expect no cross-tenant row. |
| B-10 | `secretref://` names are not namespaced per tenant (likely, resolver not implemented). | Resolve under a per-tenant prefix, reject path separators and `..` at registration. | Cross-tenant case in the T22 secrets suite. |
| A-03 | The budget ledger port has no reservation key, so a retried `reserve_budget` double-reserves and a crash leaves `reserved` raised. | `budget_reservations` table keyed by `(tenant_id, run_id, reservation_key)`, port `reserve(uow, run_id, key, kind, amount)` and `settle(uow, key, actual)`, recovery rule at the ceiling. | Reserve twice with one key, assert one increment. Kill between reserve and settle. |
| A-04 | `dependency_vector_hash` accepts any entries, so an approval can omit POLICY, MODEL_PROFILE, PROMPT or CAPABILITY and stay APPROVED after they change. | Domain builder with required kinds per purpose, reject unknown `dep_type` and duplicates. | Property test: changing any one revision changes the hash. |
| C-18 | `dependency_versions` has no production writer. Runtime component versions (Presidio, recognizers, tokenizer) may be missing from the vector (possible). | Make both explicit acceptance criteria of TASK-25 and the owning policy and connector tasks. | Writer test per component. |

A-03 and A-04 are code defects in files this session does not own. They are listed as blockers because the reviewer asked for them to be "resolved or explicitly accepted as deferred before the operational-readiness gate". An explicit deferral by the integration owner moves them to the optional list.

### Deploy and Compose

| ID | Finding | Required change |
|---|---|---|
| B-03 / C-05 | The T06 role model differs from the deployed bootstrap. In Compose `rf_admin` is the cluster superuser (T06 asserts it is not), `01-roles.sh` creates no `rf_backup` and no Temporal read-only role, Compose has no `backup` volume, the `migrate` service has no DSN, and the images differ (Compose `16.6`, CI `16.9`). | Create `rf_admin` as a non-superuser or document the superuser model and parameterize T06. Add `rf_backup` and a Temporal read-only role to the bootstrap, add the `backup` volume or rewrite DEP-RB-03 around host-side tools, set `RELAYFORGE_MIGRATE_DSN`. Run the T06 catalog tests against a database bootstrapped by `01-roles.sh`. Align or double the Postgres versions. Our ops tools already restore as a superuser and as a member role in tests (`test_backup_restore_pg.py`), which covers part of this. |
| C-17 | No behavioral TLS or HSTS check (SEC-57, SEC-97, SEC-44). The Caddyfile serves HTTP only with `auto_https off`, and HSTS on HTTP is ignored by browsers. | T22 or T26 oracle item and a CI step with a throwaway certificate that checks the redirect, HSTS over HTTPS only and the minimum TLS version. Needed before any public demo (DEP-20). Our tools now default to `sslmode=verify-full` for network hosts. |

### CI and release gate

| ID | Finding | Required change |
|---|---|---|
| C-01 | The release gate cannot pass on a main merge commit. Stage workflows run on pull requests and non-main pushes, `ci-release` matches runs by exact SHA, and `ci-fast` has no `workflow_dispatch`. `spk-03-rls/rls` is a mandatory stage but path-filtered. `ci-reliability/chaos` passes only if the nightly saw the commit. | Add `workflow_dispatch` to `ci-fast`. Write the release procedure (tag a commit with green runs, or dispatch every stage on the release ref). Remove the path filter from the mandatory `spk-03-rls` stage or document an exemption. |
| C-02 | Eight jobs sit outside the release policy, so a red result blocks nothing: `ci-browser/shell`, `ci-integration/compose-config`, `ci-integration/examples`, `ci-integration/retention`, `spk-02-temporal`, `spk-04-presidio`, `spk-05-connectors`, `spk-06-sse`. `CI_STRATEGY.md` says "every stage job". | Per job: add to `release_policy.json` or state why not in `CI_STRATEGY.md`. Our `gate-review` checks only the policy to workflow direction. Extending it to compare job lists both ways is deferred, see [REVIEW_RESPONSE.md](REVIEW_RESPONSE.md) (C-02). |
| C-03 | The `operations` job in [ci-integration.patch](ci-integration.patch) would skip its PostgreSQL tests without `RF_PG_BIN`. | Our patch now sets `RF_PG_BIN`. The owner applies the patch, runs the job once and records the run URL. Integrated verification stays PENDING until then. |
| C-15 | The traceability checker validates evidence by URL shape only (no check that the run exists, succeeded, ran the job or ran the tests), fails open without `git`, and the generator's `|`-joined evidence breaks the checker, so no row can reach `VERIFIED`. | Separate columns for the evidence fields, then query `actions/runs/<id>` and `/jobs` for `conclusion`, `head_sha`, job name and JUnit test IDs. |

## Optional improvements

Not needed for the gate. Take them when the owning task is scheduled.

| ID | Area | Finding | Suggested change |
|---|---|---|---|
| B-06 | migrations | Identity lookup matches an empty issuer and subject after a pooled identity transaction (reproduced). Fails open in an edge case. | `CHECK (issuer <> '' AND subject <> '')`, or `NULLIF(current_setting(...), '')`. Extend `assert_clean_checkout`. T06 test on a reused connection. |
| B-07 | migrations | Outbox `payload`, `workflow_id` and `delivery_note` are not constrained to IDs, and `rf_relay` reads them across tenants. | CHECK or trigger on payload keys per `kind`, pattern on `workflow_id`, T06 test. |
| B-08 | tests/security | No T06 test for role membership (a service role added to `rf_admin`, `rf_backup` or `pg_read_all_data` would pass). | Catalog test over `pg_auth_members`. |
| B-05 | backend | Relay, API and worker entrypoints are stubs, so OBX-13 ("set `app.tenant_id` before acknowledging") has no code. | Keep A2 evidence scoped to the database layer. Add a relay-process test when the relay task lands. |
| B-13 | backend | `EMAIL_PATTERN` leaves fragments for underscore hostnames, non-ASCII local parts, long local parts and many-label hosts. | Widen the label class, drop the 64 character start truncation, add canaries, lower the fragment length in the leak assertion. |
| A-01 | reasoning-worker | Replay cache sweep stops at the first unexpired head entry, so one 60 s token pins later short tokens. Valid tokens can be refused as `REPLAY` when the cache is full of expired ids. Availability only, fails safe. | Full sweep before refusing at capacity, distinct reason for a full cache, mixed-lifetime test in `auth.test.ts`. |
| A-02 | architecture docs | Replay protection is per process and per replica, and SECURITY.md does not say so. | State best effort and single replica in SEC-91 and DEPLOYMENT. Bind to a body hash or share `jti` tracking if replicas are planned. |
| A-05 | backend | MCP egress control does not exist and SPK-05 is not run, so SEC-81 and SEC-82 are UNVERIFIED (correctly). | Two layers: network egress allowlist for the connector worker, and a public `httpx` client or transport hook with a startup self-test and an SDK-upgrade test. Keep the requirement UNVERIFIED until SPK-05 produces evidence. |
| A-06 | backend | No token estimator and no measured error bound, so the budget reservation can under-estimate. | One estimator per model profile with rounding up, margin on the input estimate, estimate versus actual in `model_calls`, missing estimator is `CONTEXT_BUDGET_EXCEEDED`. |
| A-07 | backend | Caller-side duties no code enforces yet: dispatch must always call `consume`, `decide` must check the approve permission, `can_reuse_for_retry` takes no `TenantContext`. | Enforce in the API and dispatch tasks. Add a `TenantContext` argument. |
| A-08 | backend | `router.py` calls private `auth._exchange`, the sealed login cookie is stateless for 600 s, `sessions.revoke(None)` was not traced. | Expose `exchange`, test a replayed callback, trace `revoke(None)`. |
| C-16 | `.gitleaks.toml` | The path-only allowlist silences every rule for `tests/fixtures/service_token_vectors.json`. | `paths` plus a `regexes` entry with `condition = "AND"`, or a `.gitleaksignore` fingerprint. Our checker now accepts that form and reports the current form as a warning. |
| C-20 | supply chain | No project licence (owner decision), 21 copyleft entries pending review, six `reasoning-worker` dev-dependency advisories (one critical) that `--omit=dev` hides in `ci-security`. | Owner decisions. Disclosed in [supply-chain.md](../evidence/operational-readiness/supply-chain.md). |
| C-14 (part) | `scripts/ci/redact_logs.py` | The shared redactor lacks `PGPASSWORD=`, pgpass lines, SQL `PASSWORD '...'`, `-pass pass:` and PEM blocks. | Our tools add these patterns in `scripts/ops/ops_common.py`. Move them into the shared redactor so artifacts benefit too. |

## Not verified by the reviewers

Behavior on `postgres:16.6`, Compose startup, GitHub Actions behavior of the patch and of gate matching, `gitleaks` suppression, the encrypted round trip (no `openssl`), the Presidio pipeline, and any Python unit suite that needs `hypothesis` (reviewer A could not collect them). Findings that depend on these carry the reviewers' own "possible" or "likely" labels.

## Stack integration gaps (tests/integration/stack)

`tests/integration/stack` runs against the real Compose stack (profiles `app,demo`) and covers: service state and health, one-shot exit codes, migrations at head, runtime role privileges, FORCE ROW LEVEL SECURITY on tenant tables, unauthenticated API rejection, `/health/live` and `/health/ready`, worker pollers on namespace `default` and task queue `rf-workflow`, Dex discovery and JWKS reachable from the API. The following scenarios are not covered because the product behavior does not exist yet. They are gaps, not faked tests.

| Gap | Needed product behavior |
|---|---|
| Frontend in the stack | `ci-browser/e2e` requires a `frontend` Compose service (or the API serving the built app) behind caddy on port 8080. Neither exists, so that job fails by design until the frontend owner adds it. |
| Seeded login principal | Done: `scripts/ci/provision_ci_identity.py` runs the backend provisioning entry point, see "CI identity provisioning" below. `scripts/ci/check_ci_identity.py` stays the fail-closed verifier. |
| Approval flow | An approval command through the API and the workflow wait and resume. |
| Dispatch | Outbox relay starting a workflow on Temporal from an admitted run, observed end to end. |
| Recovery | Killing the worker or relay mid-run and observing reconciliation. |
| Example services in the browser stack | `examples/compose.demo.yml` empties `dex_config.yaml` in the examples job, so it is not combined with the login stack. The examples run in `ci-integration/examples`. |

## CI identity provisioning

Status: wired. Blocked `ci-browser/e2e` and `ci-integration/integration` until the backend added the entry point.

Entry point used: `python -m relayforge.entrypoints.provisioning ensure-member --profile ci --issuer http://localhost:8080/dex --dex-user-id <uuid> --email ci-user@example.test --workspace ci-workspace --role operator`. `scripts/ci/provision_ci_identity.py` runs it with `docker compose run --rm --no-deps` on the `migrate` service (image `relayforge-api`, secret `pg_admin`, network `data`) with `--entrypoint /bin/sh -ec`. The wrapper exports `RELAYFORGE_MIGRATE_DSN` from `/run/secrets/pg_admin` inside the container exactly like the `migrate` service, so the entry point connects as `rf_admin` and no password is in argv, the Compose model or the log. The guards are set per call: `RELAYFORGE_PROVISIONING_PROFILE=ci` (must equal `--profile`), `RELAYFORGE_PROVISIONING_ISSUERS=http://localhost:8080/dex` (exact issuer allowlist) and `RELAYFORGE_ENV=ci` (anything but production). Exit 0 is done, 2 is refused. The call is idempotent and prints only IDs.

Subject mapping: `make_dex_identity.py` writes the random Dex `userID` to `GITHUB_ENV` as `E2E_DEX_USER_ID` (not secret). The entry point computes the token `sub` from it with `dex_subject(userID, connector "local")`, the protobuf encoding Dex uses for the password database, so CI never handles the encoded value.

Order in both jobs: stack start, verify, Provision the CI identity (supported entry point), `check_ci_identity.py`, then the tests. The provisioning step has no `if:`, `continue-on-error` or `|| true`. `check_ci_identity.py` is unchanged: it logs in through the gateway and requires `GET /v1/me` to return 200 with a principal, workspace, roles and permissions. A failed provisioning step fails the job before the verifier.

## T06 and recovery_mode_events

`test_forced_rls_on_every_tenant_table` failed on `recovery_mode_events`, which migration 0004 creates with a `tenant_id` column and no RLS by design (`0004_hardening.sql`: `REVOKE ALL ... FROM PUBLIC`, rf_admin owns it; `tests/security/expectations.py` lists it in `TABLES_WITHOUT_RLS`). The test now exempts exactly that table (`RLS_EXEMPT`) and the new `test_recovery_mode_events_is_owner_only` asserts the premise: owner `rf_admin`, no privilege of any kind for `rf_api`, `rf_worker`, `rf_relay`, `rf_grader` (table and column level), PUBLIC absent from the ACL, no column ACLs. `rf_backup` holds SELECT only, through the 0003 default privileges that let a dump read every public table. That differs from "rf_admin only" in the migration comment, which concerns service roles. `alembic_version` and `security_audit_events` are not exempted, they did not fail. With 0004 present all `rf_backup` checks execute (pending list empty). `ci-t06.yml` now requires 19 executed live tests.

## Not SRE-owned, reported to the principal

- Frontend contract drift: the frontend still uses the old membership route and lacks the new error codes (`/v1/memberships` and related codes).
- `docs/REQUIREMENTS_TRACEABILITY.md` is out of date, regenerate with `scripts/ci/gen_traceability.py`.
- `ci-supply-chain`: api and worker report 60 and caddy 2 CRITICAL/HIGH findings with no upstream fix. Pending owner decision, the gate is not relaxed.

## Supply-chain gate decisions (needs owner confirmation)

| ID | Finding | Decision and follow-up |
|---|---|---|
| F-SC-1 | SEC-69 says findings "above the agreed threshold" fail the build, and TEST_STRATEGY asks for "no unreviewed critical vulnerability". No document, `release_policy.json` or `ci-security` setting defines the Trivy threshold (`ci-security` uses `npm audit --audit-level=high`). | `ci-supply-chain` fails on CRITICAL and HIGH image findings, fixed or unfixed, no ignore file, no per-CVE ignores. The full all-severity report is still uploaded. The owner must confirm the threshold. |
| F-SC-2 | Run 46883024529: frontend 104, caddy 210 and gateway 231 Trivy findings at all severities. The CRITICAL/HIGH counts are not known until the next run. | Superseded by FEAT-001 of task-final-sre-wave5: bases are re-pinned by digest, see `IMAGE_VULNERABILITY_REMEDIATION.md`. |
| F-SC-3 | `types-protobuf` is a declared runtime dependency of `temporalio` 1.9.0 (stubs only) and reached the images despite `--no-dev`. | `deploy/docker/backend.Dockerfile` uninstalls it from the venv in the api and worker builds. The content check still rejects any `types_*` distribution. |

## Image vulnerability upgrade requests (other owners)

Source: Trivy reports from run 46883907513. SRE-owned base image fixes are in `docs/operations/IMAGE_VULNERABILITY_REMEDIATION.md`. These items need a lockfile change by the owner. SRE did not edit any lockfile.

| ID | Owner and file | Package | Installed | Fixed in | Finding ids | Request |
|---|---|---|---|---|---|---|
| F-IMG-1 | backend, `backend/uv.lock` | `temporalio` (wheel bundling `temporalio/bridge/Cargo.lock`, seen in api and worker) | 1.9.0 | A release whose bridge uses pyo3 >= 0.29.0, quinn-proto >= 0.11.15, rustls-webpki >= 0.103.13, zip >= 9.0.5 | pyo3 0.20.3: GHSA-36hh-v3qg-5jq4. quinn-proto 0.11.9: CVE-2026-31812, GHSA-4w2j-m93h-cj5j. rustls-webpki 0.102.8: GHSA-82j2-j2ch-gfr8. zip 2.2.2: CVE-2025-29787, CVE-2026-115905, CVE-2026-115909. | Upgrade `temporalio` to the newest release, re-lock with `uv lock`, run the backend and workflow tests, and confirm the Cargo.lock in the wheel no longer lists those versions. If no release fixes all seven, record the residual in the remediation doc. |
| F-IMG-2 | SRE and backend | Debian base | see remediation doc | not fixed by Debian | 96 findings, 9 source packages | No lockfile action. Wave 2 moved the base to `python:3.12.16-slim-trixie`. Confirm with the next `ci-supply-chain` run and run the backend tests in the image. |
| F-IMG-3 | gateway, `reasoning-worker/package-lock.json` | none | none | none | none | The scan found no CRITICAL or HIGH finding in the application `node_modules`. All 68 node-pkg findings were in npm bundled with the base image, now removed from the runtime stage. No request. |
| F-IMG-4 | frontend, `frontend/package-lock.json` | none | none | none | none | The frontend runtime image ships only static files. No request. |

Verification still pending: the rebuilt images have not been scanned. Compare the next `ci-supply-chain` reports against this list, in particular the caddy gobinary class.
