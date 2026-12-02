# Round A, Reviewer B: data model, authorization, RLS, API contracts and relay isolation

Reviewer identity: fresh-context sub-agent of the Kiro orchestrator. No session ID is exposed to this agent, so none is recorded.
Reviewed commit: `cb19867ec4a2b8a172ad7dcef3ddd09af37d01ff`, branch `feat/operational-readiness`, diffed against `origin/chore/ci-strategy`. Review date: 2026-12-02 (sandbox clock).
Scope: `docs/DATA_MODEL.md`, relay sections of `docs/LLD.md` (OBX-13), `backend/migrations` (sql 0001-0003, versions), `contracts/`, `backend/src/relayforge/api`, `entrypoints/relay.py`, `tests/security` (T06), plus the four investigations named in the task. No implementation file was modified. The only file written in the repository is this one.

Severity scale: Blocker, Major, Minor, Info. Confidence follows the review convention: confirmed (reproduced or read at the cited lines), likely, possible.

# T06 and the A2 gate: production grants verified, backup role and erasure coverage are not

T06 passes on the production migrations (855 passed, 0 skipped on PostgreSQL 16.2), and it does check production role grants, forced RLS, tenant boundaries and relay column and policy limits against the live catalog. The A2 gate is still not closable from this commit. T06 builds its own role model, which differs from the deployment bootstrap. No CI run for this SHA and no recorded review exist yet. `rf_backup` cannot dump a freshly migrated database, and erasure covers artifacts only.

Watch for: (1) `pg_dump` as `rf_backup` fails on a fresh migration, and T06 does not catch it (confirmed, reproduced). (2) T06 runs against a role model that Compose does not create: `rf_admin` is a superuser in Compose, T06 asserts it is not, and Compose creates no `rf_backup` (confirmed by reading). (3) The tenant erasure job removes artifact blobs only. Run content, proposals, entity values, outbox, idempotency keys and sessions remain after a job reports VERIFIED (confirmed). (4) SQL adapter tenant binding is unimplemented and the design question is still open in SECURITY.md (confirmed).

A2 stays OPEN. See B-04 for the closure criteria and what is missing.

**Verdict**: NEEDS_CHANGES

## High-level view

The relay isolation design holds up at the database layer. `rf_relay` has two cross-tenant surfaces, the `outbox` policies and the `relay_command_status` view, and column grants plus T06 negative tests bound them. T06 as written is a real test of production migrations: it applies Alembic from an empty database, compares the live catalog with a manifest written from the data model, and exercises every readable table of every role. Its blind spot is the environment. It creates roles itself, so it cannot see what the deployment bootstrap does or fails to do.

The `rf_backup` grants shipped in revision 0003 are incomplete. The operations audit (`BACKUP_ROLE_AUDIT.md`) is right on findings 1 to 3, and I reproduced all three independently. Nothing in T06 would have noticed.

Tenant erasure is narrower than the requirements. The job engine is careful (idempotent, resumable, legal-hold aware), but the only erasure target is `artifacts`. Nothing sets a tenant to DELETING, nothing erases business rows, and several data categories have no purge job at all.

The SQL adapter, the relay process and the API process are stubs in this commit. Tenant binding for external databases and credential namespacing are therefore design questions, and one is documented as open. The privacy filter's email pattern leaves fragments for hostnames with underscores and for non-ASCII local parts, and the canary set does not contain either shape.

<details>
<summary>Issues (13)</summary>

1. **B-01 rf_backup cannot dump** (Major, confirmed) — add `GRANT SELECT ON ALL SEQUENCES IN SCHEMA public TO rf_backup` in `_apply_grants`, or grant `pg_read_all_data` in the bootstrap; add a T06 test that runs `pg_dump` as `rf_backup`.
2. **B-02 rf_backup grants skipped silently or never applied** (Major, confirmed) — the grant block is skipped without notice when the role is missing, and has no default privileges for later revisions. Raise a warning, add `ALTER DEFAULT PRIVILEGES`, or use `pg_read_all_data`.
3. **B-03 T06 role model differs from the deployed bootstrap** (Major, confirmed) — Compose runs `rf_admin` as a superuser, creates no `rf_backup`, and uses Postgres 16.6 while CI uses 16.9. Run T06 (or a bootstrap smoke test) against the Compose bootstrap, or align the two.
4. **B-04 A2 closure criteria unmet** (Major, process) — record a green `ci-security` run on the exact SHA, record this review in `REVIEWS.md`, and correct the stale TASK-18 and TASK-56 status rows.
5. **B-05 Relay and API processes are stubs** (Minor, confirmed) — the OBX-13 behavior "set `app.tenant_id` before acknowledging" has no code and no test of the real caller. Add a relay-process test when TASK for the relay lands, and keep A2 evidence scoped to the database layer.
6. **B-06 Identity lookup matches empty issuer and subject after a pooled identity transaction** (Minor, confirmed) — add `CHECK (issuer <> '' AND subject <> '')` on `principals`, or make the policy reject empty settings; add a T06 test on a reused connection.
7. **B-07 Outbox payload is not constrained to IDs** (Minor, confirmed) — `payload`, `workflow_id` and `delivery_note` are free text that `rf_relay` reads across tenants. Add a schema check or trigger limiting payload keys, and a T06 test.
8. **B-08 No T06 test for role membership** (Minor, confirmed absence) — assert that no service role is a member of `rf_admin`, `rf_backup` or a `pg_*` predefined role.
9. **B-09 SQL adapter tenant binding is undefined** (Major, confirmed gap) — close SECURITY.md open issue 11 before the SQL adapter task starts; require a per-tenant database or credential, or a tenant column checked by the adapter, with a test on a multi-tenant external database.
10. **B-10 Secret references are not namespaced per tenant** (Major, likely) — a tenant with `connector:write` could name another tenant's secret file. Namespace `secretref://` by tenant in the `SecretResolver` and validate at connector registration.
11. **B-11 Erasure removes artifacts only** (Major, confirmed) — extend erasure to the tables that hold content (RET-05), define how a tenant reaches DELETING (RET-14), and document Temporal history handling (RET-12).
12. **B-12 Retention classes without a job, and unset durations kept forever** (Major, confirmed) — add purge targets for operational and ephemeral tables, and report an unset class instead of silently skipping it (RET-01).
13. **B-13 Email canaries miss real internal address shapes** (Minor, confirmed at regex level) — extend `EMAIL_PATTERN` for underscores, non-ASCII local parts and long local parts; add canaries for those shapes and assert on the whole fragment, not only fragments of 8 or more characters.

</details>

<details>
<summary>Details</summary>

## How I verified

I started a disposable PostgreSQL 16.2 cluster outside the repository (native binaries from the briefing, unix socket only, non-root `ecs-user`, trust authentication on the socket, no secrets involved). I installed Python dependencies into a venv outside the repository from the package index, not from `backend/uv.lock`, so library versions are the latest available rather than the locked ones. I ran the T06 suite exactly as `ci-security.yml:106` does, with `RELAYFORGE_TEST_ADMIN_DSN` pointing at the scratch cluster: `855 passed` in 32 s, no skips, no errors. CI additionally requires at least 700 tests and zero skips (`ci-security.yml:111-122`). I did not check any GitHub Actions run for this SHA. The scratch cluster and venv were removed afterwards.

This branch changes no file under `backend/`, `contracts/`, `tests/security` or `.github` relative to the base (the diff is operations documents, scripts and operations tests). The data-layer findings therefore describe code that already exists on the base, and they were reviewed because the task asked for the latest source.

## What T06 verifies on the production migrations, and what it cannot see

T06 calls the production `upgrade()` (`conftest.py:30-42`), so revision 0003's Python grant logic runs, and compares the live catalog with `expectations.py`, which is written from DATA_MODEL section 7 rather than from the migrations (`test_catalog_and_grants.py:201-234`). It covers forced RLS on 59 tables, every readable (role, table) pair under both tenants, cross-tenant UPDATE and INSERT, pooled-connection leakage, and the relay's table, column and state-transition limits, including the two `USING (true)` policies (`0003_rls.sql:68-70`, asserted exhaustive at `test_catalog_and_grants.py:91-99`).

What T06 cannot see is anything the fixture decides for itself: how roles are created, which role owns the database, which Postgres build runs, and whether `rf_backup` can do its job (B-01, B-03). It also does not exercise the relay, API or worker processes, which are one-line stubs (B-05).

## Relay isolation and the cross-tenant policies

I found no path from `rf_relay` to run goals, proposal arguments or approvals. The remaining relay concerns are below.

### B-05 Relay, API and worker processes are stubs (Minor, confirmed)

Requirement: DATA-RLS-04 and LLD OBX-13 (the relay sets `app.tenant_id` to the claimed row's tenant before writing the acknowledgement); TASK-56.
Evidence: `backend/src/relayforge/entrypoints/relay.py:1`, `api.py:1` and `worker.py:1` each contain a single docstring line. `tenant_context.py:35-43` is the helper the relay is meant to use.
Consequence: T06 emulates the relay with SQL statements (`test_relay_isolation.py:154-213`). It shows the database permits only the documented moves. It does not show that a real relay claims, sets the tenant and acknowledges in that order, so a relay bug that acknowledges without the tenant setting would fail closed (zero rows updated) but would not be caught as a defect before runtime.
Correction: keep A2 evidence explicitly scoped to the database layer, and add a relay-process test in the task that implements `relay.py`.
Verification status: confirmed by reading.

### B-07 Outbox payload is not constrained to IDs (Minor, confirmed)

Requirement: DATA-RLS-04 ("neither table holds business data"), SEC-95, DATA-T31 ("IDs and bounded references only").
Evidence: `0001_tables.sql:518` constrains `payload` only by size (`pg_column_size(payload) <= 2048`). `workflow_id` (`:515`) and `delivery_note` (`:522`) are unconstrained text. `0003_rls_roles_grants.py:34-38` grants `rf_relay` SELECT on all three, and the policy at `0003_rls.sql:68` has no tenant filter. `rf_api` and `rf_worker` have INSERT on `outbox` (`0003_rls_roles_grants.py:98-99`). No trigger in `0002_integrity.sql` mentions `outbox`.
Consequence: the guarantee that the relay never reads business data across tenants rests on every producer writing IDs only. A producer bug, or a future change that copies a goal or argument into the payload, would put up to 2 KB of tenant content in front of a role that can read every tenant's outbox.
Correction: add a CHECK or trigger that restricts payload keys per `kind` (for example `{watermark}` for SIGNAL_COMMAND) and a pattern for `workflow_id`. Add a T06 test that inserts an out-of-schema payload and expects rejection.
Verification status: confirmed by reading the DDL and grants. Not run, because the fix does not exist yet.

### B-08 No T06 test for role membership (Minor, confirmed absence)

Requirement: DATA-ROL-01 (service roles are not owners, not superusers, not `BYPASSRLS`).
Evidence: `test_catalog_and_grants.py:136-147` checks the role flags and object ownership. A search of `tests/security` for `pg_auth_members`, `rolinherit` and `SET ROLE` finds only one `RESET ROLE` at `test_audit_and_immutability.py:54`.
Consequence: a bootstrap that adds a service role to `rf_admin`, `rf_backup` or `pg_read_all_data` would pass T06 while defeating every RLS and grant assertion.
Correction: add a catalog test over `pg_auth_members` for the four service roles.
Verification status: confirmed by search. Not reproduced, because no such bootstrap exists today.

## Identity lookup and the empty setting

### B-06 Identity lookup matches empty issuer and subject after a pooled identity transaction (Minor, confirmed)

Requirement: DATA-RLS-05, DATA-RLS-03.
Evidence: `0003_rls.sql:54-55` filters `principals` on `issuer = current_setting('app.issuer', true) AND subject = current_setting('app.subject', true)`. After a transaction that set these with `is_local = true` (`tenant_context.py:54-57`), the setting on that connection reads as an empty string, not NULL. `0001_tables.sql:25` declares `issuer text NOT NULL, subject text NOT NULL` with no non-empty check. `assert_clean_checkout` (`tenant_context.py:26-31`) inspects only `app.tenant_id`.
Reproduction: on the scratch cluster, after migrating, I set one principal to issuer `''` and subject `''` as `rf_admin`. As `rf_api` on a fresh connection with nothing set, `SELECT count(*) FROM principals` returned 0. After one `identity_transaction`-style transaction committed on the same connection, with no identity set, the same query returned 1, `current_setting('app.issuer', true)` returned `''`, and `SELECT count(*) FROM tenants` also returned 1 through the matching `identity_lookup` policy on `tenants`.
Consequence: limited. The token verifier rejects an empty `sub` (`jwks.py:122-124`), and a row with empty values must exist first. It is still a fail-open edge in a policy that DATA-RLS-05 describes as failing closed, and T06 (`test_tenant_isolation.py:182-187`) only tests fresh connections, so the pooled case is untested.
Correction: add `CHECK (issuer <> '' AND subject <> '')` to `principals`, or compare with `NULLIF(current_setting(...), '')`. Extend `assert_clean_checkout` to the two identity settings. Add a T06 test on a reused connection.
Verification status: confirmed, reproduced on PostgreSQL 16.2.

## rf_backup grant completeness (independent verification of BACKUP_ROLE_AUDIT.md)

### B-01 rf_backup cannot dump a freshly migrated database (Major, confirmed)

Requirement: DATA-ROL-01 (`rf_backup` read-only, `BYPASSRLS`), SRD RET-09 (backups tested by restore), DEP-RB-03 step 1.
Evidence: `0003_rls_roles_grants.py:192-204` grants `USAGE` on the schema and `SELECT ON ALL TABLES IN SCHEMA public` and nothing on sequences. The schema has one sequence, `outbox_ordinal_seq`, behind the identity column `outbox.ordinal` (`0001_tables.sql:512`).
Reproduction: I created `rf_admin` (`BYPASSRLS`, not superuser), `rf_backup` (`BYPASSRLS`, not superuser) and the four service roles on a new 16.2 cluster, ran the production `upgrade()` as `rf_admin`, then `pg_dump -Fc` as `rf_backup`. Result: `pg_dump: error: query failed: ERROR: permission denied for sequence outbox_ordinal_seq` (query `SELECT last_value, is_called FROM public.outbox_ordinal_seq`), exit 1. After `GRANT SELECT ON ALL SEQUENCES IN SCHEMA public TO rf_backup` the dump exits 0. A separate role with `BYPASSRLS` and `GRANT pg_read_all_data` (the audit's option B) also dumps with exit 0 and no other grants.
Why T06 passes anyway: `test_catalog_and_grants.py:157-164` checks `has_table_privilege` for tables only. `test_catalog_and_grants.py:250-255` checks sequences only for the four service roles.
Correction: option A or B of `BACKUP_ROLE_AUDIT.md` is sound. I recommend B in the bootstrap (it also covers future tables and sequences) plus a T06 test that runs `pg_dump` as `rf_backup` against the migrated scratch database and checks per-tenant row counts after restore (SPK-03 step 8 already specifies this check).
Verification status: confirmed, reproduced. Behaviour on the pinned `postgres:16.6` image is not tested here, same limit as the audit.

### B-02 rf_backup grants are skipped silently or missing for later revisions (Major, confirmed)

Requirement: DATA-ROL-01, DEP-RB-03.
Evidence: the grant block is wrapped in `IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'rf_backup')` (`0003_rls_roles_grants.py:197`) with no `ELSE`. Compose creates no `rf_backup` at all (`deploy/postgres/01-roles.sh:9-14` creates the four service roles and the two Temporal roles). The migration has no default privileges.
Reproduction: on the same cluster, (a) a table created by `rf_admin` after the migration gave `permission denied for table later_t` for `rf_backup`; (b) a second `BYPASSRLS` role created after the migration failed `pg_dump` with `permission denied for table alembic_version`, so a role created after the migration job gets no grants and nothing in the migration output says so.
Consequence: if the operator creates `rf_backup` after the migration job, backups fail until someone notices. The first dump after the deploy is the first signal.
Correction: as in B-01, plus raise a `WARNING` in the `ELSE` branch if the migration keeps the conditional.
Verification status: confirmed, reproduced.

The audit's finding 4 (read-only) also reproduced: `rf_backup` has no INSERT or UPDATE on `tenants` and no schema CREATE.

## Role model and environment divergence

### B-03 T06 runs on a role model that the deployment bootstrap does not create (Major, confirmed)

Requirement: DATA-ROL-01, DATA-ROL-03, TASK-56 ("T06 on the production migrations"), G2 ("production tenant isolation proven").
Evidence: `conftest.py:35-39` creates `rf_admin` as `NOSUPERUSER BYPASSRLS` and `test_catalog_and_grants.py:154` asserts `(rolbypassrls, rolsuper) == (True, False)`. In Compose, `POSTGRES_USER: rf_admin` (`deploy/compose/compose.yml:51`) makes `rf_admin` the bootstrap superuser. `01-roles.sh` creates neither `rf_admin` nor `rf_backup`. CI runs T06 on `postgres:16.9` (`ci-security.yml:94`), the Compose image is `postgres:16.6-bookworm` (`compose.yml:48`).
Consequence: T06 proves the grants and RLS for roles built by the test fixture. It would fail its own `rf_admin` assertion if pointed at a Compose database, and no job runs the migrations against the Compose bootstrap. Nothing asserts the service-role flags on a bootstrapped database. Reviewer C (C-05) reached the same bootstrap conclusion from the backup side.
Correction: either create `rf_admin` as a non-superuser in the bootstrap, or document the superuser model and make T06 parameterizable. Run the T06 catalog tests (not only the fixture roles) against a database bootstrapped by `01-roles.sh`. Align the Postgres versions or run T06 on both.
Verification status: confirmed by reading. I did not run the Compose bootstrap (no Docker).

## A2 closure

### B-04 A2 closure criteria are not met (Major, process)

Requirement: `docs/TASKS.md:56` (TASK-56: "T06 passes on the production migrations (TASK-18) and the independent review ... is recorded"), `TASKS.md:130`, `STATUS.md:11`.
Findings against the criteria:

T06 on the production migrations: met locally (855 passed, 0 skipped, PostgreSQL 16.2, unpinned libraries). Not verified on CI for this SHA. I did not query CI.
Independent review of DATA_MODEL, LLD relay sections and the grant matrix recorded in `REVIEWS.md`: this document is the review input for that record. `REVIEWS.md` and `STATUS.md:11` still say OPEN, and no entry exists.
Dependencies: `TASKS.md:78` still lists TASK-18 (migrations, roles, grants, RLS) as NOT_STARTED although revisions 0001-0003 and T06 exist, and `TASKS.md:56` lists TASK-56 as NOT_STARTED. The status rows contradict the repository.
Open defects on the same surface: B-01, B-02 and B-03 concern the production role model that G2 claims to prove.

Conclusion: A2 stays OPEN. The relay's database-level isolation is demonstrated and I found no relay cross-tenant read of business data. Closure needs the recorded CI run on the exact SHA, the status rows corrected, and B-03 resolved or explicitly accepted as a scoped limitation of T06.
Verification status: process finding, confirmed by reading `TASKS.md` and `STATUS.md`.

## SQL tenant binding and external database isolation

### B-09 SQL adapter tenant binding is undefined (Major, confirmed gap)

Requirement: SEC-79, RF-01.21 ("tenant predicates"), SEC-94, TRD SPK-05 step 1.
Evidence: `backend/src/relayforge/forge/sql/__init__.py` is a one-line stub. `SECURITY.md:499-501` (open question 11) states that tenant predicates assume the target database has tenant columns, that the example database may be single-tenant, and asks how tenant scoping is enforced in that case. It is unresolved. The only code is the spike: `spikes/spk05-connectors/connectors.py:18` hardcodes `WHERE tenant = %(tenant)s` as an ordinary caller-supplied typed parameter. The example schema (`examples/financial-reconciliation/db/schema.sql:4-12`) has no tenant column, and its read-only role sees one approved view for all callers (`db/roles.sql`).
Consequence: for any external database that holds more than one tenant's data, nothing in the repository decides who supplies the tenant value, how it is bound outside model control, or whether a credential per tenant is required. `read_secret_ref` (`DATA_MODEL.md:270`) makes the credential read-only. That bounds writes, not cross-tenant reads.
Correction: decide the model before the SQL adapter task starts. Options are a database or credential per tenant (the open question's own suggestion), or a mandatory tenant column whose value the adapter takes from `TenantContext` (PORT-24) and never from a parameter. Add a negative test on a two-tenant external database that proves tenant A cannot read tenant B's rows with a crafted parameter.
Verification status: confirmed by reading. No implementation exists to test.

### B-10 Secret references are not namespaced per tenant (Major, likely)

Requirement: SEC-93, SEC-94, INV-11, INV-18.
Evidence: `SECURITY.md:360,364` and `API_CONTRACTS.md:705-706` define `secretref://<name>` as a file name in one mounted secrets directory, resolved in the worker. `SecretResolver.resolve` takes a `TenantContext`, but no document says the tenant takes part in name resolution. `connector_revisions.read_secret_ref` is a free `{provider, ref, version}` object (`DATA_MODEL.md:270-272`) with a check only for secret-looking keys.
Consequence: a principal with `connector:write` in tenant A who guesses or learns a reference name belonging to tenant B can register a connector that makes the worker open tenant B's external database. This needs the shared secrets directory and guessable names, which is why I rate it likely rather than confirmed. The resolver is not implemented, so I could not trace it.
Correction: resolve references under a per-tenant prefix derived from `TenantContext`, reject references with path separators or a `..` segment at registration, and add a cross-tenant test to the T22 secrets suite.
Verification status: design reasoning from the documents. To confirm, read the resolver once it exists.

## Retention and erasure coverage beyond artifact deletion

### B-11 Erasure removes artifacts only (Major, confirmed)

Requirement: SRD RET-05 ("remove active data, search and retrieval index entries, cache entries and artifact references, then expire history"), RET-12 (Temporal history and visibility), RET-14 (tenant deletion authenticated, audited, separately scheduled), DATA-RET-04.
Evidence: `plan.py:39-47` defines five targets: `run_events`, `tenant_events`, `artifacts`, `audit_events` and `artifacts_erasure`. `jobs.py:367-395` dispatches only those. The erasure path (`jobs.py:271-282`, `:464-493`) requires the tenant in DELETING and a READY export, then deletes `artifact_blobs` rows and marks `artifacts` DELETED. `test_purge_jobs.py:292-321` asserts exactly that: three artifacts DELETED, one held back, the export kept. The runbook confirms the scope. Nothing in the repository sets `tenants.status = 'DELETING'`; only the test does, by direct SQL (`test_purge_jobs.py:308`).
What remains after a job reports VERIFIED: `runs.goal`, `run_clarifications`, `action_proposals.arguments`, `entity_revisions.value`, `context_envelopes`, `commands.payload`, `feedback`, `eval_cases`, `validation_reports`, `principals.display_name` and `subject`, `sessions`, `idempotency_keys`, the `outbox` and `run_events` of non-terminal or recent runs, and Temporal history. DATA_MODEL line 1029 names `ret:business` as runs, actions, receipts and entities, so these are in a defined retention class with no job.
Consequence: an operator reading `erasure ... state=VERIFIED` can reasonably believe a tenant is erased. The log line and runbook do not say that only artifact blobs were removed. RET-06 allows mandatory audit to stay, which does not cover the content tables above.
Correction: state the scope in the log line and runbook now. Add erasure targets for the content tables (with legal-hold handling on `entity_revisions`), define the DELETING transition and its audit, and document the Temporal history and visibility procedure that RET-12 requires.
Verification status: confirmed by reading `plan.py`, `jobs.py` and the integration test. I did not run the retention integration tests (they need the full retention fixtures), only the T06 suite.

### B-12 Data categories without a purge job, and unset durations silently keep data (Major, confirmed)

Requirement: SRD RET-01 ("A category with no policy MUST NOT be silently kept forever"), DATA-RET-01.
Evidence: `plan.py:96-104` skips a target whose configured days are unset (`if days is None: continue`), so a tenant with no `retention_days` entry never has events or audit purged, and nothing is reported. The classes `ret:operational` (outbox, idempotency keys, projections), `ret:ephemeral` (sessions, connector health) and `ret:business` have no job in `TARGETS` apart from the two event tables.
Consequence: `outbox` (up to 2 KB payload per row), `idempotency_keys` and expired `sessions` grow without bound. The gap is that the choice is silent instead of the explicit "retain until deleted" decision that RET-01 permits.
Correction: record a per-class decision (period or explicit retain), surface unset classes in the scheduler log or a readiness check, and add targets for the operational and ephemeral tables.
Verification status: confirmed by reading.

## Email-address privacy canaries

### B-13 Internal email shapes leave fragments (Minor, confirmed at regex level)

Requirement: SEC-34, SEC-35, SECURITY.md section 9.3 (canaries per class, fragments count as leaks).
Evidence: `presidio_filter.py:57-58` builds `EMAIL_PATTERN` from ASCII-only labels `[A-Za-z0-9-]`. The canary set (`privacy_canaries.py:8-13`) covers `.org`, `.test`, `.internal`, `.local` and a single-label host, all with plain ASCII hosts and local parts. The leak check (`test_privacy_canaries.py:65-67`) looks at fragments of 8 or more characters only.
Reproduction: I applied the exact pattern with Python `re` to candidate strings. Results: `rf@mail_host.corp.internal` matches only `rf@mail`, leaving `_host.corp.internal` in the output; `jörg.canary@corp.internal` matches `rg.canary@corp.internal`, leaving `jö`; `canary@bücher.internal` matches `canary@b`; a 70-character local part matches only its last 64 characters; `rf@a.b.c.d.e.f.g.h.i.j.k.l.m.n.corp.internal` stops after eleven labels. Underscores in internal DNS names and non-ASCII local parts (RFC 6531) are realistic in corporate directories.
Consequence: partial local parts and internal hostnames reach the model egress after masking, for those shapes. Whether another recognizer (PERSON, URL) covers the remainder in the full pipeline is untested, which is why I rate this Minor.
Correction: widen the label class to allow `_` and Unicode letters (or use `[^\s@<>()\[\],;:"']` for the local part and host), remove the 64-character start truncation by anchoring on a boundary, and add canaries for these shapes. Lower the fragment length in the leak assertion for hostnames.
Verification status: regex behaviour confirmed by execution. The Presidio and spaCy pipeline was not installed or run, so end-to-end leakage is unmeasured.

## Contracts and API surface

I read `api/auth/router.py` and `infrastructure/identity/sessions.py` against DATA-RLS-03 and DATA-RLS-05. I found no cross-tenant path in these files beyond B-06. `contracts/` is unchanged by this branch, and I did not diff it against `API_CONTRACTS.md` beyond spot checks of the connector secret-ref fields (B-10).

</details>

<details>
<summary>File map</summary>

Files this review relied on, with what I used them for. The full change set for this branch is `git diff origin/chore/ci-strategy` (70 files, operations documents, scripts and tests only).

`backend/migrations/versions/0003_rls_roles_grants.py`: grant matrix and the `rf_backup` block (B-01, B-02).
`backend/migrations/sql/0001_tables.sql`, `0002_integrity.sql`: tables, `outbox` DDL, principals (B-06, B-07).
`backend/migrations/sql/0003_rls.sql`: roles, policies, relay view (B-06, B-07).
`backend/src/relayforge/infrastructure/db/tenant_context.py`, `identity/sessions.py`, `api/auth/router.py`: tenant and identity transactions (B-06).
`backend/src/relayforge/entrypoints/relay.py`, `api.py`, `worker.py`, `forge/sql/__init__.py`: stubs (B-05, B-09).
`backend/src/relayforge/infrastructure/retention/plan.py`, `jobs.py`, `entrypoints/retention.py`: purge and erasure (B-11, B-12).
`backend/src/relayforge/infrastructure/privacy/presidio_filter.py`, `tests/security/privacy/*`: email pattern and canaries (B-13).
`tests/security/conftest.py`, `expectations.py`, `test_catalog_and_grants.py`, `test_relay_isolation.py`, `test_tenant_isolation.py`, `test_migrations.py`: T06 (B-01, B-03, B-04, B-08).
`deploy/compose/compose.yml`, `deploy/postgres/01-roles.sh`, `.github/workflows/ci-security.yml`: bootstrap and CI environment (B-02, B-03).
`docs/operations/BACKUP_ROLE_AUDIT.md`: independently verified (B-01, B-02).
`docs/DATA_MODEL.md`, `SRD.md`, `SECURITY.md`, `TASKS.md`, `reviews/STATUS.md`: requirement references (all).

</details>

**Verdict**: NEEDS_CHANGES. A2 stays OPEN until the closure items in B-04 are met and B-03 is resolved or scoped. B-01, B-02, B-03, B-09, B-10, B-11 and B-12 are Major. All other findings are Minor.
