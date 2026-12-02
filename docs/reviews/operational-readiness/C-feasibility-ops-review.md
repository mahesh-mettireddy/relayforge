# Round A, Reviewer C: feasibility, deployment, operational safety and requirement completeness

**Subject**: branch `feat/operational-readiness` against base `origin/chore/ci-strategy` (70 files, +5876).
**Reviewed commit**: `cb19867ec4a2b8a172ad7dcef3ddd09af37d01ff` (`git rev-parse HEAD`). Working tree clean apart from other reviewers' untracked files under `docs/reviews/operational-readiness/`.
**Reviewer identity**: fresh-context sub-agent, Reviewer C. No session id or model id was exposed to this session, so none is recorded.
**Environment**: no Docker, no network checks, no `gitleaks`, no `openssl`. PostgreSQL 16.2 native binaries via `RF_PG_BIN`. Scratch experiments ran outside the repository and were deleted. The only file written is this one.

Runs performed: `RF_PG_BIN=... python -m pytest tests/operations` gave 170 passed, 1 skipped (`SKIPPED_NO_OPENSSL`). Without `RF_PG_BIN`: 166 passed, 5 skipped. `python -m pytest tests/ci`: 41 passed. `python scripts/ops/check_runbooks.py`: 0 findings. `python scripts/ci/check_traceability.py`: ok. `git apply --check docs/operations/ci-integration.patch`: applies.

## Summary

No document fabricates evidence: all 20 runbooks say `Exercised: NO`, the T25 drill table says `NOT EXECUTED`, and no RTO, RPO, capacity or uptime figure appears in any file I read. I could not break overwrite protection (a second run in the same second is refused), the repository and ephemeral path guards (including a symlink into the repository), or credential handling on the command line.

They do not yet satisfy DEP-21 or DEP-RB-03 as a working procedure. `rf_backup` as migrated cannot dump (the authors found and documented this). The deploy bootstrap creates neither `rf_backup` nor a Temporal backup role, and Compose has no `backup` volume. The non-empty-database guard is bypassable. Plaintext dumps are staged inside the backup directory. Nothing enforces backup expiry or the reconcile-only restore mode. Separately, the release gate as wired cannot pass on a merge commit, the new `operations` CI job would skip its PostgreSQL tests, and the traceability checker validates evidence by URL shape only and cannot currently reach `VERIFIED` at all.

Watch for: (1) the release gate is unsatisfiable on a main merge commit and omits eight dedicated jobs (confirmed by reading); (2) the CI patch leaves the PostgreSQL tests skipped, so `release_gate_extension.py` reports NOT PROVEN (likely); (3) the restore non-empty guard accepts a database holding functions, types or large objects (confirmed by run); (4) `rf_backup` cannot dump on the migrated schema and the deploy bootstrap does not create it (confirmed); (5) no behavioral TLS verification exists for SEC-57 and SEC-97, and the Caddyfile serves HTTP only (confirmed).

**Verdict**: NEEDS_CHANGES

## High-level view

The backup and restore tooling is a careful logical-backup implementation with real PostgreSQL round-trip evidence. The remaining distance to DEP-21 is mostly outside the scripts: the role grants, the bootstrap, the Compose volume, the CI wiring and the reconcile-only worker mode do not exist or are not enforced. The tools' safety checks have a few holes, chiefly the non-empty guard, plaintext staging beside the ciphertext and the optional manifest digest.

The release gate is the larger feasibility problem. Stage workflows trigger on pull requests and non-main branch pushes, while `ci-release` runs on tags and matches runs by exact commit SHA. A merge commit on `main` therefore has no stage runs, and `ci-fast` has no manual trigger to create them. Eight CI jobs exist outside the policy, so a red result in them blocks nothing. The unapplied patch that would add the operations suite needs a PostgreSQL location it never provides.

Requirement evidence is weaker than the documents suggest. The traceability checker accepts a run URL, a SHA and a job name by regular expression and never asks GitHub whether that run succeeded or ran that job. Its input format and the generator's output format disagree, so a `VERIFIED` row currently fails the checker. The gitleaks allowlist silences every rule for one whole file. TLS and HSTS are required by SEC-57 and SEC-97, are mapped to T22 and T26, and no oracle in either test checks them.

<details>
<summary>Issues (20)</summary>

1. **C-01 Stage workflows cannot produce evidence for a main merge commit** (Major, TS-11, CI_STRATEGY 5) — `ci-fast` has no `workflow_dispatch`, and no stage workflow except `ci-eval` runs on `main` pushes or tags. Add dispatch to `ci-fast` and a documented release procedure that tags a commit with green runs, or trigger stages on the release ref.
2. **C-02 Jobs outside the release policy** (Major, TS-11, T26, T28) — `ci-browser/shell`, `ci-integration/compose-config`, `ci-integration/examples`, `ci-integration/retention`, `spk-02`, `spk-04`, `spk-05`, `spk-06` are not policy stages. `spk-03-rls/rls` is a stage but is path-filtered. Decide per job: add to policy, or document why not.
3. **C-03 Operations suite not in CI, and the patch would skip its PostgreSQL tests** (Major, TS-11, RET-09) — the patch installs `pgserver` but never sets `RF_PG_BIN`; the tests only look at `RF_PG_BIN` or `PATH`. Set `RF_PG_BIN` from the wheel in the job, then re-run the extension.
4. **C-04 `rf_backup` cannot dump the migrated schema** (Major, DEP-21, DEP-RB-03 step 1, DATA-ROL-01) — missing sequence grant, no default privileges, silent skip if the role is created late. Apply option A or B from `BACKUP_ROLE_AUDIT.md` in the backend and add a security test that dumps as `rf_backup`.
5. **C-05 Deploy bootstrap and Compose do not support DEP-RB-03** (Major, DEP-21, DEP-RB-03 steps 1 and 4) — no `rf_backup`, no Temporal read-only role, no `backup` volume, `migrate` has no DSN. `rf_admin` is the Postgres superuser in Compose, while the tests model it as NOSUPERUSER. Add the bootstrap, volume and DSN, and run the round trip against the Compose role model.
6. **C-06 Non-empty guard misses non-relation objects** (Major, T25 safeguard 9, DEP-RB-03 restore step 2) — a database holding only a function and an enum, or a large object, is accepted and populated. Count functions, types, extensions, large objects and non-default schema contents, or require that the target did not exist before the run.
7. **C-07 Plaintext dump staged in the backup directory** (Major, DEP-21, RET-09) — `backup.py:144` and `restore.py:134` write unencrypted dumps next to the ciphertext. A kill leaves them behind. Stream `pg_dump` into `openssl`, or stage on a private 0700 directory outside the backup target.
8. **C-08 Backup expiry is checked at restore only** (Major, RET-09, RET-08) — nothing deletes expired sets. Add an enforced expiry tool or state plainly that expiry enforcement is operator-manual and keep RET-09 open.
9. **C-09 Manifest integrity is optional and ciphertext is unauthenticated** (Minor, RET-09) — a manifest with extended expiry and a deleted `.sha256` sidecar restores cleanly. Require the sidecar, make `--expected-manifest-sha256` required outside the drill, and consider an authenticated cipher.
10. **C-10 Backup set consistency is advisory** (Minor, DEP-21, DEP-RB-03 steps 2 to 3) — one-database sets are accepted, quiesce is a warning, and counts are read before `pg_dump` in separate transactions, so a write in between makes restore report a false STOP. Require all three kinds, refuse without quiesce attestation or record it prominently, collect counts after the dump.
11. **C-11 `reopen_gate.py` is a file check and reconcile-only mode does not exist** (Major, DEP-RB-03 restore step 4, DEP-21, T25 safeguard 3 and 6) — the gate changes nothing, accepts any non-empty file as a report, and no worker switch for `rf-write` and `rf-model` exists in code or Compose. Rename or label it as advisory, validate report structure, and treat DEP-21 as unmet until T25 runs.
12. **C-12 Restore ordering contradiction and stranded partial database** (Minor, DEP-RB-03 restore step 2) — printed instructions and the runbook say recreate roles after restore, the role audit says before, and a failed `pg_restore` leaves a populated database. Fix the order and preflight the role and `SET ROLE` membership.
13. **C-13 Role and credential-file guards are incomplete** (Minor, DEP-21, DATA-ROL-01) — `temporal` (the live service role) passes the backup denylist, restore allows `postgres` and `rf_admin`, and `--pgpassfile` is never checked for location or mode. Add a Temporal allowlist, and check the pgpass file like the key file.
14. **C-14 Output redaction is a pattern backstop with gaps** (Minor, T22 oracle 4) — `PGPASSWORD=`, pgpass lines, `PASSWORD '...'`, `-pass pass:` and key material pass through `redact()`. Keep credentials out of stdout (they are today), and add these patterns as defence in depth.
15. **C-15 Traceability evidence is syntactic, and `VERIFIED` is unreachable** (Major, TS-20) — no check that the run exists, succeeded or contains the named job, and the generator's `|`-joined evidence splits into extra columns that the checker mis-reads. Fix the format, then query the Actions API for conclusion, `head_sha`, job and JUnit.
16. **C-16 Gitleaks allowlist silences all rules for a whole file** (Minor, T28 oracle 1) — `.gitleaks.toml` path-only entry. Combine `paths` with a targeted `regexes` condition or a fingerprint, and make `validate_fixture_is_synthetic` check what its name says.
17. **C-17 No TLS or HSTS behavioral verification, HTTP-only ingress, no `sslmode` on ops connections** (Major, SEC-57, SEC-97, SEC-44) — no test, oracle or CI step exercises TLS. Add an HTTPS and redirect check with a throwaway certificate, and let the ops tools pass `sslmode` (default `verify-full` for non-socket hosts).
18. **C-18 Dependency-version records in the Context Engine have no writer** (Minor, CTX-10, DATA-CAS-03) — `dependency_versions` is read by the approvals store and seeded by tests, never written by production code. Possible gap: runtime component versions (Presidio, recognizers, tokenizer) are not in the envelope vector. Make both explicit acceptance criteria of TASK-25.
19. **C-19 Wording in the audit documents overstates verification** (Nit, TS-20, NFR-16) — `BACKUP_ROLE_AUDIT.md:25` reads as verified on the pinned 16.6 image, options A and B have no committed test, `DEPLOYMENT_OPTIONS.md` provider facts have no archived copy. Qualify the wording and store the output.
20. **C-20 Supply-chain residuals** (Nit, T28 oracle 3 and 5) — no project licence, 21 copyleft entries pending owner review, and 6 dev-dependency advisories in `reasoning-worker` that `ci-security` ignores through `--omit=dev`. Authors disclosed all three, and I did not re-run the scans.

</details>

<details>
<summary>Details</summary>

## Release gate cannot be satisfied on a main merge commit (C-01) and does not cover eight jobs (C-02)

Severity Major. Requirements: TS-11 (CI MUST run the listed checks), CI_STRATEGY section 5. Verification: confirmed by reading; no GitHub run was possible.

`scripts/ci/verify_release_gate.py:30-35` lists runs with `head_sha=<tag commit>` and takes the newest run per workflow name. The stage workflows trigger as follows (`.github/workflows/*.yml`): `ci-fast` on `pull_request` and `push` with `branches-ignore: [main]` (lines 3-6) and no `workflow_dispatch`; `ci-security`, `ci-integration` and `ci-browser` on the same plus `workflow_dispatch`; `ci-reliability` on `pull_request`, nightly `schedule` and dispatch only (lines 6-10); `ci-eval` on dispatch, nightly and `push` to `main`. A tag push triggers none of them, because a workflow with only a `branches` filter does not run on tags. The recent history uses merge commits (`7ef4090 Merge pull request #23`), and a merge commit has no PR-head runs. The gate therefore reports NOT_STARTED for `ci-fast/*` on any merge commit, and `ci-fast` cannot be dispatched to fix it. `ci-reliability/chaos` is only satisfiable if the nightly run happened to see exactly that commit.

Separately, `spk-03-rls/rls` is a mandatory stage (`docs/evidence/release_policy.json:19`) but `spk-03-rls.yml:5-10` filters on `spikes/spk03-rls/**` and a few other paths. For any commit that does not touch them there is no run, and the stage is NOT_STARTED.

Jobs that exist and are not in the policy: `ci-browser/shell` (`ci-browser.yml:31`), `ci-integration/compose-config` (line 32), `ci-integration/examples` (line 116), `ci-integration/retention` (line 176), and the workflows `spk-02-temporal`, `spk-04-presidio`, `spk-05-connectors`, `spk-06-sse`. A failure in `retention` or `examples` leaves the gate green. `docs/CI_STRATEGY.md:7-16` describes the release as requiring "every stage job", which the policy file does not match. `gate-review` in `scripts/ops/supply_chain/checks.py` checks only the policy-to-workflow direction, so it cannot find these.

Correction: add `workflow_dispatch` to `ci-fast`, write the release procedure (tag the commit whose PR-head or dispatched runs are green, or dispatch every stage on the release ref before tagging), and either add the eight jobs to `release_policy.json` or list them with a reason in `CI_STRATEGY.md`. Extend `gate-review` to compare job lists in both directions.

## Operations suite: not wired, and the patch leaves PostgreSQL tests skipped (C-03)

Severity Major. Requirements: TS-11, RET-09 (tested by restore), DEP-21. Verification: patch behavior confirmed by running the extension against local JUnit output; the CI runner's `PATH` is likely, not confirmed.

Nothing under `.github/` or `scripts/ci/` mentions `tests/operations`, `check_runbooks.py` or `supply_chain` today. `docs/operations/ci-integration.patch` would add an `operations` job. Its install line is `python -m pip install pytest pgserver` (patch line 31). `tests/operations/test_backup_restore_pg.py:34-40` finds binaries only through `RF_PG_BIN` or `PATH`, and the pgserver wheel puts them under `site-packages/pgserver/pginstall/bin`, which is on neither. The four PostgreSQL tests would skip (without `RF_PG_BIN` I reproduced 5 skips: these four plus the openssl test, which skips only where `openssl` is missing). `release_gate_extension.py:56-57` treats any skip as a failure, so `mandatory suites: NOT PROVEN` and `ci-release` fails every time. Running the same suite with `RF_PG_BIN` set produced the one openssl skip here, which would not occur on an Ubuntu runner, so the fix is only the environment variable. `CI_INTEGRATION_PATCH.md:46` says "pgserver (pip wheel) or another PostgreSQL" without stating the variable.

The patch also keys the evidence step to `ci-fast` for the release SHA, which ties back to C-01.

Correction: in the job, resolve the wheel's bin directory and export `RF_PG_BIN` before `pytest`. State this in `CI_INTEGRATION_PATCH.md`. Run the job once and record the run URL before the patch is called verified.

## rf_backup grants, bootstrap and Compose do not support DEP-RB-03 (C-04, C-05)

Severity Major. Requirements: DEP-21, DEP-RB-03 steps 1 and 4, DATA-ROL-01. Verification: C-04 confirmed by run (authors' test and my full-suite run); C-05 confirmed by reading.

`docs/operations/BACKUP_ROLE_AUDIT.md:3` and findings 1 to 3 state the defect: `GRANT SELECT ON ALL TABLES` omits `outbox_ordinal_seq`, there are no default privileges, and `0003_rls_roles_grants.py:197` skips the grant when the role does not yet exist. The tests mask this in the sense that matters for CI: `test_grants_as_migrated_decide_whether_rf_backup_can_dump` (`test_backup_restore_pg.py:137`) passes whether the defect exists or not, and every round-trip test grants sequences by hand first (lines 153, 196, 226). Nothing fails when the backend remains unfixed. The backend change is outside this task, so this is a hand-off that needs an owner and a failing test.

Compose does not match the model the tests use:
- `deploy/postgres/01-roles.sh` creates no `rf_backup` role and no read-only Temporal role. `grep rf_backup deploy/` returns nothing.
- `deploy/compose/compose.yml:51` sets `POSTGRES_USER: rf_admin`, which makes `rf_admin` the cluster superuser. The tests create it as `NOSUPERUSER BYPASSRLS CREATEDB` (`test_backup_restore_pg.py:98`). The restore evidence therefore does not cover the restore role that Compose actually has.
- `compose.yml:30-31` declares only `pg-data`. `DEPLOYMENT.md:106` lists a `backup` volume and DEP-RB-03 step 3 writes to `/backup/...` inside the postgres container. The tools run on the host with `--host`, so the document and the scripts describe two different procedures.
- The `migrate` service (`compose.yml:204-216`) sets no `RELAYFORGE_MIGRATE_DSN`, and `entrypoints/migrate.py` exits 2 without it. `runbooks/README.md` already says this.

Correction: add the `rf_backup` and Temporal read-only roles to the bootstrap, add the `backup` volume or rewrite DEP-RB-03 around host-side tools, fix the grants (option B in the audit is the smaller change), add a backend test that dumps as `rf_backup`, and rerun the round trip with `rf_admin` as a superuser.

## Restore guard bypass: non-empty database (C-06)

Severity Major. Requirement: T25 assertion 9 ("restore into an existing non-empty database is refused"), DEP-RB-03 restore step 2. Verification: confirmed by run on PostgreSQL 16.2.

`restore.py:33-38` decides emptiness from `pg_class` rows and extra schemas. In my run a database `precious` containing only `CREATE FUNCTION public.important()` and `CREATE TYPE public.mood AS ENUM` was accepted. After `run_restore` it held 61 restored tables and the original function, so the tool mixed restored data into a database that was not empty. A second run created a database with one large object (`lo_create`) and was also accepted, and the large object remained. Extensions, publications, event triggers and roles-owned objects are likewise invisible to the query.

The existing test (`test_backup_restore_pg.py`, the `not empty` assertion in `test_round_trip_with_sequence_grant`) only covers a database that already contains the restored tables.

Correction: when the database exists, refuse unless it contains no user functions (`pg_proc` outside system schemas), no non-extension types, no large objects, no extensions beyond `plpgsql` and no objects in any non-system schema. A stricter option that needs no catalog list is to create the database in the tool and refuse if it already exists. Add the two cases above as tests.

## Plaintext staging, manifest integrity and expiry (C-07, C-08, C-09)

Severity Major for C-07 and C-08, Minor for C-09. Requirements: DEP-21 and RET-09 (encrypted, expiry enforced and documented). Verification: C-07 confirmed by reading; C-08 confirmed by reading and by search; C-09 confirmed by run.

`backup.py:144` writes `.<kind>.dump.staging` into the new backup set before encryption, and `restore.py:134-138` writes the decrypted dump to `.restore_staging_<pid>` inside the backup directory. Both are removed in `finally`. A SIGKILL, an OOM kill or a power loss leaves a mode-0600 plaintext copy of the entire database inside the backup target, which is the directory that is later copied off-host. A stale `.restore_staging_<pid>` also makes a later run with a recycled pid fail with an uncaught `FileExistsError`. A read-only backup mount (a typical immutable off-host copy) breaks restore for the same reason, because staging is created in the read-only directory. Correction: stream `pg_dump` through `openssl` and decrypt through `pg_restore` stdin or a private 0700 staging directory on local storage.

Expiry: `expires_utc` is computed in `backup.py:112` and checked only in `restore.py:47-51`. No script deletes an expired set, and no document assigns that duty with a date. RET-09 says "Backup expiry MUST be enforced and documented". The manifest note and the runbook document it. Enforcement is absent. Correction: add a purge tool that lists and, with an explicit flag, destroys expired sets, or record in the traceability row that RET-09 is partially met.

Integrity: `ops_common.py:281` verifies the sidecar only if it exists, and `--expected-manifest-sha256` is optional. I extended `expires_utc` to 2099 in a copy of a real manifest, deleted `manifest.json.sha256`, and `restore.py` accepted it. The cipher is AES-256-CBC without authentication, so the ciphertext checksum inside the same unauthenticated manifest is the only integrity control. This needs write access to the backup directory, which is why it is Minor. Correction: fail when the sidecar is missing, require the off-host digest for any non-drill restore, and consider `openssl` with an AEAD mode or `age`.

## Backup set consistency (C-10)

Severity Minor. Requirements: DEP-21 (application and Temporal databases), DEP-RB-03 steps 2 and 3. Verification: confirmed by run for the count race; the rest by reading.

`backup.py:39-48` accepts any non-empty subset of kinds, so `--database app=relayforge` alone yields a valid, restorable "backup set" with exit 0 that does not meet DEP-21. `backup.py:200` only prints a warning when `--quiesce-attested` is absent, and the manifest records `quiesce_attested: false` without restore ever reading it. `_dump_all` collects tenant counts and watermarks (`backup.py:141`) in separate psql sessions before `pg_dump` runs. With a single insert landing between those steps, restore returned `count_mismatches == ['outbox']` and exit 3 for a backup that was valid. Under real quiesce that cannot happen, but quiesce is honor-system. Correction: require all three kinds unless `--partial` is given and recorded, fail or label the manifest when quiesce is not attested, and take counts from the same exported snapshot as the dump (`pg_dump --snapshot`) or after it.

## reopen_gate and reconcile-only mode (C-11)

Severity Major. Requirements: DEP-RB-03 restore step 4, DEP-21, T25 assertions 3 and 6. Verification: confirmed by reading and search.

`reopen_gate.py` states that it "changes nothing" (line 3). It checks that a JSON file has the required keys, that `backup_id` equals the manifest digest, and that a report file with the stated SHA-256 exists. Any file passes as a reconciliation report, including an empty one, and `authorized_by` is a free string. Nothing consults the restore result (`count_mismatches`, `rls_gaps`) or the SQL checks. The output "authorization file is complete and consistent" is accurate, but runbooks and the drill plan call exit 0 a gate before relay, worker, gateway and API start, and nothing in Compose or the entry points reads it.

The mode it protects does not exist either. `grep -rn "rf-write\|rf-model\|reconcile" backend/src deploy` finds nothing, and `DEPLOYMENT.md` defers the switch to "the LLD" and to SPK-02. `RESTORE_RECONCILE_ONLY.md:7` says to treat the property as unverified, which is correct. It means T25 assertion 3 (write adapter counter stays zero) has no mechanism to test yet.

Correction: describe `reopen_gate.py` as a record-keeping check in its docstring and in `T25_RECOVERY_DRILL.md`, require the report to name every unresolved intent from `action_intents_claimed`, and keep DEP-21 `NOT_STARTED` until T25 runs. Add the reconcile-only task-queue switch to a named task.

## Restore order, role guards, redaction (C-12, C-13, C-14)

Severity Minor. Verification: C-12 confirmed by reading and by run; C-13 confirmed by run; C-14 confirmed by run for the listed patterns, COPY-row exposure is possible only.

`restore.py:183` and `RESTORE_RECONCILE_ONLY.md:18` tell the operator to recreate roles after restore. `BACKUP_ROLE_AUDIT.md:61` says roles must exist before restore, and the dump contains `ALTER ... OWNER TO rf_admin` and grants that name roles. Restoring as a `CREATEDB` role that is not a member of `rf_admin` failed with `must be able to SET ROLE "rf_admin"` and left database `rr_nomember` populated (I checked it exists afterwards). The error text says to drop it, which is correct, but a preflight on role existence and membership before `CREATE DATABASE` would avoid the stranded database.

`DENIED_BACKUP_ROLES` (`ops_common.py:32`) names only `rf_*` and `postgres`, so `temporal` (the live Temporal service role with DML on both databases) passes the check, and `temporal_schema` is stopped only by the owner-object check. `DENIED_RESTORE_ROLES` allows `postgres`, `rf_admin`, `temporal` and `temporal_schema`. `--pgpassfile` is passed to libpq without checking location or mode, unlike the key file. For the Temporal databases, `deploy/postgres/01-roles.sh` provides no read-only role, so the compliant path does not exist yet.

`redact()` (`ops_common.py:49`) removed URL userinfo, `password=` pairs and bearer tokens in my samples. It let through `PGPASSWORD=...`, a pgpass line `host:5432:*:user:secret`, `PASSWORD '...'` SQL, `-pass pass:...` and a bare key string. The tools do not emit those today, because credentials only travel as `PGPASSFILE` paths and the key as a file path, so this is defence in depth. One path deserves a test: `pg_restore --exit-on-error` can report `CONTEXT: COPY table, line N` with row content, and `restore.py:146` prints the first 500 characters of stderr. That would put tenant data on stdout (possible; I could not provoke a COPY error).

## Traceability evidence is syntactic and the VERIFIED path is broken (C-15)

Severity Major. Requirements: TS-20 (no "all tests green" claim without artifacts), and the evidence rule in the `docs/REQUIREMENTS_TRACEABILITY.md` header. Verification: confirmed by run in a throwaway clone.

`check_traceability.py:41-51` accepts a `VERIFIED` row if the run field matches `https://github.com/<owner>/<repo>/actions/runs/<digits>`, the commit is a 40-character SHA that is an ancestor of `HEAD`, the job field is non-empty, and the named T-IDs are a subset of the requirement's. No code asks GitHub whether the run exists, belongs to this repository, concluded `success`, ran that job, or ran those tests. The URL in `status_overrides.csv` for the five `IN_PROGRESS` rows (run 46802325893) is likewise not checked. The ancestor test is skipped when `git` is unavailable (`_is_git()`), which fails open.

In a clone I added `DEP-21,VERIFIED,<url>,<HEAD sha>,ci-fast/nonexistent,T25` to `status_overrides.csv` and ran `gen_traceability.py`. It wrote the row with the four evidence fields joined by `|` (`gen_traceability.py:35`) into a Markdown table whose cells the checker also splits on `|`. The checker then read the job name as the owning task and reported four findings ("needs the 40-character commit SHA", "needs the job name", "must name tests", "owning task missing"). So no requirement can reach `VERIFIED` today. That fails closed, which protects the release, but the first real attempt will block on this format bug, and the fix will expose the syntactic-only check.

Correction: escape or relocate the extra evidence fields (separate columns), then have the checker, or a step in `ci-release`, fetch `actions/runs/<id>` and `/jobs` and require `conclusion == success`, `head_sha == commit`, the named job, and a JUnit test list that contains the declared T-IDs. DEP-21 and RET-09 stay `NOT_STARTED`, which is correct until then.

## Gitleaks allowlist (C-16)

Severity Minor. Requirement: T28 oracle 1. Verification: config and fixture structure read; `gitleaks` is not installed here, so the suppression behavior is not re-run. The authors' run (`supply-chain.md`) reports exit 0 over 71 commits.

`.gitleaks.toml:5-7` allowlists `tests/fixtures/service_token_vectors\.json` by path only. Gitleaks then ignores every rule for that file, so a real token or key added to it later passes `ci-security/secrets`. The file today holds one JWT (277 characters), one 45-character test secret and plain fields. The claim "Synthetic, never valid outside tests" is a comment, and `validate_fixture_is_synthetic` (`checks.py:50`) only rejects PEM headers and invalid JSON, so it does not test what its name says. `review_gitleaks` flags any `regexes` entry as dangerous (`checks.py:32-33`), which steers authors away from the narrower option. `tests/fixtures/identity_keys.py` generates keys per session and needs no exception.

Correction: restrict the exception to the one token with `regexes` plus `paths` (gitleaks `condition = "AND"`), or use a fingerprint in `.gitleaksignore`. Change the checker to require exactly that form and to compare the file's secret-like strings with the allowed one.

## TLS and HSTS have no behavioral verification (C-17)

Severity Major. Requirements: SEC-57 (TLS, HSTS, HTTP redirects to HTTPS), SEC-97 (Caddy MUST terminate TLS and send HSTS), SEC-44. Verification: confirmed by reading and search; no run is possible without Docker.

`deploy/caddy/Caddyfile:4` sets `auto_https off`, listens on `:8080`, and sends `Strict-Transport-Security` (line 8) on plain HTTP, where browsers ignore it. The comment says TLS is configured per deployment. `compose.yml:189` publishes only 8080. SEC-57 and SEC-97 map to T22 and T26 (`SECURITY.md:374,378`), and the oracles of T22 (`TEST_STRATEGY.md:364`) and T26 (lines 399-408) contain no check for a redirect, a certificate, a TLS version or HSTS over HTTPS. `grep` for `Strict-Transport` in `tests/` finds nothing. DEP-RB-01 and `DEPLOYMENT.md:587` leave the certificate source undecided. The documents do not claim TLS for dev or demo (SEC-92), so this is a gap in verification and not a false claim. It matters before any public demo (DEP-20).

For the new tools, `Conn.args()` (`ops_common.py:88`) and `Conn.env()` never set `sslmode`, so libpq defaults to `prefer`. Over a network host, the pgpass credential and the full dump travel without a guarantee of TLS and without server verification. The authors' tests use a unix socket.

Correction: add a T26 or T22 oracle item and a CI step with a throwaway certificate that checks HTTP to HTTPS redirect, `Strict-Transport-Security` on HTTPS only, and the minimum TLS version. Add `--sslmode` to the ops tools, defaulting to `verify-full` for non-socket hosts.

## Context Engine dependency-version records (C-18)

Severity Minor. Requirements: CTX-10 (envelope carries a dependency version vector), DATA-CAS-03, DATA-HSH-02. Verification: writer absence confirmed by search; the runtime-component gap is possible.

The specification is complete: `CONTEXT_ENGINE.md:83-90` defines the vector and `DATA_MODEL.md:377-379` the `dependency_versions` table. In code, `infrastructure/approvals/repository.py` reads `dependency_versions` (lines 309, 328) and tests seed it (`tests/security/dbseed.py:106`). No production code inserts or updates a row, and TASK-25 (context engine) and the policy and connector tasks that DATA-CAS-03 assigns the writes to are `NOT_STARTED` in `docs/TASKS.md:85`. This is expected at this stage, but nothing records that these tasks carry the writer as an acceptance criterion.

Possible, separate: the vector lists policy, privacy, grants, capability and artifact versions but no version of the software that filters context (Presidio, the spaCy model, custom recognizers) or the tokenizer estimator. `SECURITY.md:292` already wants "recognizer versions and configuration" in the privacy report. To confirm, check whether `privacy_version` is defined to include those. If not, a model or recognizer upgrade changes context content without invalidating any envelope hash.

## Documentation accuracy (C-19, C-20)

Severity Nit. I looked for fabricated evidence and found none. Every runbook is `Exercised: NO`, `T25_RECOVERY_DRILL.md` is `NOT EXECUTED`, and the evidence tables name what was not verified (openssl AES path, Temporal restore, 16.6 image, reconcile-only behavior). `check_runbooks.py` enforces the NO/YES-with-link rule and rejects numeric RTO, RPO, uptime and capacity statements, with a narrow pattern set. Paths referenced in `docs/operations/*.md` and the evidence files all exist. The findings are about wording:

`BACKUP_ROLE_AUDIT.md:25` says options A and B "were verified on PostgreSQL 16 (the pinned image is `postgres:16.6-bookworm`)". Verification ran on 16.2, and the evidence file says the 16.6 image is unverified. Neither option has a committed test, so a reader cannot reproduce "Verified" for B. `DEPLOYMENT_OPTIONS.md` records provider limits "fetched 2026-12-02 with `web_fetch`" with no stored copy; the document itself says to re-read them, which is the right caveat. `CI_INTEGRATION_PATCH.md` says the patch applies cleanly (confirmed with `git apply --check`) and that integrated verification is pending.

Residual supply-chain items the authors disclosed and I did not re-run: no project licence (T28 oracle 5), 21 copyleft-flagged entries (LGPL `psycopg`) awaiting owner review, and six `reasoning-worker` dev-dependency advisories, one rated critical, that pass `npm audit --omit=dev` in `ci-security`. These are owner decisions, listed so they are not lost.

## Not verified by this review

Encrypted round trip (no `openssl`), any behavior on `postgres:16.6`, the Temporal restore path, Compose startup, GitHub Actions behavior of the patch and of gate matching, and `gitleaks` suppression. Findings that depend on them are marked above.

</details>

<details>
<summary>Files reviewed</summary>

Primary: `docs/DEPLOYMENT.md` (sections 4, 10, 12), `docs/TEST_STRATEGY.md` (T22, T25, T26, T28), `docs/CI_STRATEGY.md`, `docs/REQUIREMENTS_TRACEABILITY.md`, `docs/SECURITY.md` (SEC-44, 57, 97), `docs/CONTEXT_ENGINE.md`, `docs/DATA_MODEL.md` (DATA-T20, DATA-CAS-03), `deploy/compose/compose.yml`, `deploy/postgres/01-roles.sh`, `deploy/caddy/Caddyfile`, `.github/workflows/*.yml`, `scripts/ci/{release_gate,verify_release_gate,check_traceability,gen_traceability,redact_logs,detect.sh}`, `docs/evidence/{release_policy.json,status_overrides.csv}`, `.gitleaks.toml`, `tests/fixtures/service_token_vectors.json` (structure only, values not printed).

New tooling: `scripts/ops/{backup,restore,ops_common,reopen_gate,release_gate_extension,check_runbooks}.py`, `scripts/ops/supply_chain/checks.py`, `tests/operations/{conftest,test_backup_restore_pg}.py`, `docs/operations/*`, `docs/runbooks/*`, `docs/evidence/operational-readiness/*`.

Full diff: `git diff origin/chore/ci-strategy`.

</details>

**Verdict**: NEEDS_CHANGES
