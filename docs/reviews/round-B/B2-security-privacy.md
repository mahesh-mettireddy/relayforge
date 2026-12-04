# B2 Security, authorization, privacy and tenant isolation review

| Field | Value |
| --- | --- |
| Reviewer | B2 |
| Persona | `egm-design` Design Critic Goldfish (`tools/egm-up/agents/design_critic.md`) |
| Mode | REVIEW |
| Standard | `tools/egm-up/resources/document_standards/implementation-readiness-standard.md` (plus `resources/execution_instructions.md`) |
| EGM revision | `a05c9c7c53e92188ba2c10f8f63a59eab19a2572` |
| Reviewed SHA | `4b26605a029d340fc307eb4127255c41c997be79` (`git -C /projects/sandbox/wt/review-b rev-parse HEAD`) |
| Independence mechanism | Fresh context, no conversation history. Read-only worktree `/projects/sandbox/wt/review-b`; this file is the only write. I did not open any other review report or author narrative. I listed `docs/reviews/round-B/` once and saw only the file name of another report. I read `docs/operations/OWNER_ACTIONS.md` and `docs/ADR.md` (ADR-29) only to check approvals and declared trade-offs. One probe script ran from `/tmp/b2_probe.py` (outside the repository) against the unmodified source. |
| Scoped inputs | `docs/SECURITY.md`; `docs/governance/*.md`; `application/provisioning/**`; `infrastructure/provisioning/**`; `entrypoints/provisioning.py`; `scripts/ci/provision_ci_identity.py`; `scripts/demo/{up,lib}.sh`; `api/auth/**`; `infrastructure/identity/**`; `infrastructure/policy/evaluator.py`; `domain/policy/**`; `forge/{registry,netpolicy,write_gate}.py`; `forge/files/adapter.py`; `worker/activities/shadow_privacy.py`; `migrations/sql/0004_hardening.sql`; `deploy/compose/compose.yml`; `examples/compose.demo.yml`. Followed into: `infrastructure/db/{mutations,eval_api_store,activation_api_store,grant_store}.py`, `entrypoints/worker.py`, `worker/registry.py`, `forge/sql/adapter.py`, `application/provisioning/settlement_workflow.py`, `application/shadow/plan.py`, `api/schemas_contracts.py`. All paths below are under `backend/src/relayforge/` unless they start with `docs/`, `deploy/`, `examples/` or `scripts/`. |

Paths are relative to the repository root.

## Severity counts

| Blocker | Major | Nit |
| --- | --- | --- |
| 1 | 7 | 7 |

## Verdict

**NEEDS_CHANGES.** The `exact_fields` bypass of Presidio is declared in ADR-29 but not bounded. As used by the demo contract it removes privacy filtering from every SQL ledger row before persistence (B2-01). Further Major findings concern the CSV and structural-name bypasses, the missing review of `exact_fields`, production guard fail-open, a scope wider than the owner approval, provisioning as a superuser, and a self-asserted write gate. The write path itself is unregistered, the privilege model of the scoped roles is sound, and RLS and session handling show no escalation (see "Checked, no finding").

---

## Findings

### B2-01 [Blocker] `exact_fields` exempts whole subtrees, and the demo contract declares container names

- **Evidence.** `backend/src/relayforge/worker/activities/shadow_privacy.py:70-76`: `_walk` returns any value unscanned when its key is in `self._exact`, whatever the value type (`if exact or ...: return value`). A key that holds a list or object is therefore exempt down to every leaf. `backend/src/relayforge/application/provisioning/settlement_workflow.py:46-49` declares `EXACT_FIELDS` containing `rows`, `inputs`, `rules`, `exceptions`, `baseline`, `counts`. `forge/sql/adapter.py:147` returns `data={"rows": data}`, so declaring `rows` exempts every column of every ledger row, including free-text columns. `application/shadow/plan.py:137-140` and `api/schemas_contracts.py:134-137` only check uniqueness, at most 100 names and a 1..255 length. The existing unit test `tests/unit/worker/test_shadow_privacy.py:65-73` shows the intended semantics: `rows` with nothing declared masks `memo`, and declaring only `trade_ref` masks `memo`. The demo declaration defeats that.
- **Counterexample (run against the reviewed tree).** `StructuredFieldFilter(inner, {"rows","amount"})` on `{"rows":[{"memo":"Call John Smith 555-1234"}],"other":"John"}` returned `{'rows': [{'memo': 'Call John Smith 555-1234'}], 'other': '<MASKED>'}`. A contract author with `contract:write` can declare any container name and persist unfiltered rows as artifacts. Nothing in the contract model limits what `rows` contains.
- **Confidence.** confirmed.
- **Failed requirement.** SEC-34, SEC-35, THR-08, THR-09, INV-05 (output filtered before it reaches context or persistence); ADR-29 point 6 describes the declaration as "column and key names whose values carry business identifiers and amounts", not containers. The briefing's test of "bounded and declared" is not met: declared yes, bounded no.
- **Proposed fix.** (1) Make the exemption leaf-only: when a key is exact and its value is a `dict` or `list`, recurse with the exemption cleared for the children unless a child key is itself declared. (2) Replace the flat name list with `{name: kind}` where `kind` is `decimal`, `date` or `identifier`, and only skip scanning when the value parses as that kind. A value that does not parse is scanned. (3) Remove `rows`, `inputs`, `rules`, `exceptions`, `baseline`, `counts` from `EXACT_FIELDS` and declare the real column names. (4) Reject container-looking names and names such as `memo`, `name`, `email`, `text` at publish time (`ContractStore.publish`, `parse_plan`).
- **Acceptance test.** (a) `exact={"rows"}`, payload `{"rows":[{"memo":"Call John Smith 555-1234"}]}` returns `memo` masked. (b) `exact={"amount"}` with `amount="Call John 555-1234"` is scanned because it is not a decimal. (c) Publishing a contract whose `exact_fields` contains `rows` answers 422. (d) A T08 canary seeded in a SQL `memo` column of the demo contract is absent from the stored `shadow_input` artifact.

### B2-02 [Major] Undeclared names are always exempt once any field is declared

- **Evidence.** `shadow_privacy.py:37` defines `STRUCTURAL = {"sha256","source","spec","counts","entries","result_sha256"}`; `:68` merges it into `self._exact`; `:76` applies it at any depth in any mapping; `:101` applies it to CSV header names. `filter` only skips the structural merge when no field is declared (`:126`), so a contract that declares one field activates the bypass for these six names everywhere.
- **Counterexample.** With `exact={"amount"}`, `{"rows":[{"source":"John Smith 555-1234","spec":"ssn 123-45-6789","memo":"x"}]}` returned `source` and `spec` unmasked and `memo` masked. A CSV with header `memo,source,amount` returned the `source` column unmasked (`Jane Roe 555`). A ledger column or file column named `source`, `spec`, `entries` or `counts` is plausible in real data.
- **Confidence.** confirmed.
- **Failed requirement.** SEC-34, SEC-35. The exemption is not declared by the contract, so the ADR-29 statement "declaration is stored in each artifact" does not cover it (`worker/activities/deterministic.py:342` stores only the declared list).
- **Proposed fix.** Apply `STRUCTURAL` only to the top-level keys of the adapter envelope (file adapter: `text`, `sha256`, `source`; compute: `spec`, `counts`, `entries`, `result_sha256`), keyed by capability, not by name at every depth. Never apply it to CSV headers or to row mappings.
- **Acceptance test.** The two counterexamples above return `source` and `spec` masked. The file adapter envelope still passes with a stable content hash.

### B2-03 [Major] CSV header row is never scanned, and a headerless CSV leaks its first data row

- **Evidence.** `shadow_privacy.py:98-99`: `header = rows[0]; table = [header] + [...]`. Row 0 is copied without a slot, whatever it contains.
- **Counterexample.** `a.csv` body `John Smith,555-1234\nAlice,999\n` returned `John Smith,555-1234` untouched and masked only the second row. Any customer file without a header row, or with a PII value in the first row, bypasses Presidio for that row. Applies only when `exact_fields` is non-empty (`:126`).
- **Confidence.** confirmed.
- **Failed requirement.** SEC-34, SEC-35.
- **Proposed fix.** Treat row 0 as a header only when every cell is in the declared set or matches `^[A-Za-z_][A-Za-z0-9_ ]{0,63}$`. Otherwise scan it as data. Alternatively scan header cells and let a masked header produce `INPUT_ALTERED`.
- **Acceptance test.** The headerless body above returns both rows masked. A normal header still keeps the body byte for byte.

### B2-04 [Major] `exact_fields` has no review gate and the security documents do not declare it

- **Evidence.** ADR-29 (`docs/ADR.md`, Consequences, "An operator reviews the list at publication") states a control that no code implements. `infrastructure/provisioning/workspace_steps.py:162-181` publishes the draft through the scoped publisher with no review step, and `ContractStore.publish` checks only `contract:publish` and the content hash. `docs/SECURITY.md` has no mention of `exact_fields` (grep over SEC-34, THR-08, THR-09 and the T08 canary methodology, section 9.3). `docs/interface-requests/fin-runtime.md:22` records moving the declaration to the privacy version as an open request. The author of the draft (engineer) decides the exemption and nobody else sees it.
- **Confidence.** confirmed for the missing code and document entries.
- **Failed requirement.** SEC-34, SEC-38 (canary tests of the real paths), SEC-27 spirit (author decides own exemption).
- **Proposed fix.** Add a SEC-34 exception clause and a THR-08 row to `docs/SECURITY.md` that names `exact_fields`, its bounds from B2-01, and the residual risk. Require a `privacy:write` principal other than the draft author to approve a non-empty list (or move it into the privacy version, as the interface request proposes). Add a T08 canary that runs the deterministic path with `exact_fields` set.
- **Acceptance test.** Publishing a contract with a non-empty `exact_fields` and no approving principal answers 403/409. `docs/SECURITY.md` lists the clause. A canary in a non-declared column is absent from artifacts, logs and events.

### B2-05 [Major] The production refusal fails open when `RELAYFORGE_ENV` is unset or has another name

- **Evidence.** `application/provisioning/guard.py:23` refuses only when the value is `production` or `prod`. An unset variable gives `""`, which passes. `guard.py:1-5` says "Nothing here has a default that allows"; the environment check does. `deploy/compose/compose.yml` never sets `RELAYFORGE_ENV` for `migrate`, `api`, `relay` or `worker`, including under the `production` profile (`caddy` carries `profiles: [demo, production]`, line 230). Only the CI script and `scripts/demo/up.sh:216` pass it by hand. `tests/security/provisioning/test_provisioning_db.py:129-130` cover `production` and `Production` only. No test covers an unset variable or `staging`/`live`.
- **Counterexample.** On a production-like host, `docker compose run migrate ... provisioning ensure-member --profile dev` with `-e RELAYFORGE_PROVISIONING_PROFILE=dev -e RELAYFORGE_PROVISIONING_ISSUERS=<prod issuer>` and no `RELAYFORGE_ENV` creates a new tenant and an `operator` principal, using the `rf_admin` password from the `migrate` service. The other two gates (profile and issuer) are operator-supplied in the same command, so they do not independently protect production.
- **Confidence.** confirmed for the code path; the blast radius depends on who can run `docker compose run migrate`.
- **Failed requirement.** SEC-06, INV-20 (demo-only accounts, no default privileged identity), the stated guard design.
- **Proposed fix.** Fail closed: require `RELAYFORGE_ENV` to be one of `dev`, `ci`, `demo`, `test` and refuse everything else. Set `RELAYFORGE_ENV=production` in the compose `production` profile for `migrate`. Keep the lower-case/strip handling.
- **Acceptance test.** Unset, empty, `staging` and `live` all refuse with `PRODUCTION_REFUSED` (or `ENV_NOT_ALLOWED`) and write nothing. Add them to the parametrized `test_refusals_write_nothing`.

### B2-06 [Major] Scoped publisher, evaluator and activator can be minted outside the owner-approved scope

- **Evidence.** `docs/operations/OWNER_ACTIONS.md:43`: "Bootstrap must verify the CI profile, synthetic issuer and disposable workspace before any grant ... The approval applies only to disposable CI." Only `register-ci-sql-read` calls `guard.require_ci_fixture` (`entrypoints/provisioning.py:145`). `ProvisioningService.ensure_scoped_member` (`service.py:77-107`) and `ensure_demo_workspace` run for any profile in `PROFILES = ("dev","ci","demo")` and any existing provisioned slug. `scripts/demo/up.sh:216-224` uses `--profile demo`, and `docs/governance/demo-provisioning-decisions.md` extends the scoped roles to the demo ("The demo adds no permission that the CI profile does not already hold") while it shows `Status: OPEN` with owner decisions pending. `OWNER_ACTIONS.md:17` still reads "Implementation and validation pending" although the code is merged. The governance record therefore does not show an owner approval for the demo or dev profiles.
- **Confidence.** confirmed (code and records).
- **Failed requirement.** Owner approval boundary of OWNER_ACTIONS #11; SEC-74 (demo has narrowly scoped, prevalidated resources only).
- **Proposed fix.** Either record an owner approval that names the `demo` profile and the demo workspace in `OWNER_ACTIONS.md` and `demo-provisioning-decisions.md` (and close its OPEN status), or add an owner-approved workspace allowlist (`ci-workspace`, `DEMO_WORKSPACE`) to `ensure_scoped_member`. Update row 11 to its true state.
- **Acceptance test.** `ensure-scoped-member --profile dev --workspace <any>` is refused unless the record names that profile and workspace. A repository test asserts that `OWNER_ACTIONS.md` lists every profile in `PROFILES` that can mint scoped roles.

### B2-07 [Major] Demo steps run the application stores as `rf_admin`, so RLS and role-based triggers do not execute

- **Evidence.** `entrypoints/provisioning.py:192` builds `PgDemoSteps(lambda: psycopg.connect(dsn), ...)` with `RELAYFORGE_MIGRATE_DSN`, the `rf_admin` login. `infrastructure/provisioning/workspace_steps.py:89-97` passes that connection to `ConnectorStore`, `ContractStore`, `EvalApiStore`, `RunStore` and others. `0004_hardening.sql:93-98` keys its guards on `current_user = 'rf_worker'` and `'rf_api'`, and `0004_hardening.sql:289` says `rf_admin` is the bootstrap superuser that bypasses RLS by attribute. `OWNER_ACTIONS.md:20` requires the authenticated APIs "so membership, RLS, audit, revision and evidence checks execute". Permission checks run (`has_permission`), but RLS and the `rf_api`/`rf_worker` trigger branches do not. A tenant filter bug in these stores would not be caught by the demo or by CI.
- **Counterexample.** Add a store query that omits `tenant_id`. Under `rf_api` it returns zero foreign rows; under this entry point it returns rows of every tenant, and `ensure-demo-workspace` still passes.
- **Confidence.** confirmed.
- **Failed requirement.** Owner-approved design text of OWNER_ACTIONS #11; DATA-RLS-01/02 evidence value of the demo and CI runs.
- **Proposed fix.** Use `rf_admin` only for `PgProvisioningRepository.ensure_member`. Open the store connections with the `rf_api` DSN (secret `pg_api`) for the engineer, publisher, evaluator and operator steps. Mount `pg_api` in the provisioning wrapper.
- **Acceptance test.** The provisioning integration test runs `ensure-demo-workspace` with a DSN of `rf_api` for the steps and passes. A seeded cross-tenant row is not visible to any step.

### B2-08 [Major] The write gate is a format check on a self-asserted file

- **Evidence.** `forge/write_gate.py:303-306` accepts any first `|` field that fullmatches `https://github.com/<owner>/<repo>/actions/runs/<digits>`. It does not check that the run exists, succeeded, belongs to this repository and commit, or ran the named tests. The evidence file is `docs/evidence/status_overrides.csv` (committed) or whatever `RELAYFORGE_WRITE_GATE_EVIDENCE_FILE` names (`entrypoints/worker.py:73,135`). `scripts/ci/check_write_gate.py:30-46` scans only `deploy/` for the enable variable, so `examples/compose.demo.yml`, `scripts/demo/*.sh`, `.demo/runtime.env` and a `-e RELAYFORGE_ENABLE_WRITE_CAPABILITY` host-inherited value are not seen.
- **What holds today.** `entrypoints/worker.py:125-139` raises `ConfigError` even when the gate is open, `_NoWriteAdapter` (`:111-122`) fails every call, and `worker/registry.py:70-93` registers `dispatch.action` only for a `GateResult` that is open and verified for the full list. No composition root passes an open gate. The current repository evidence file has no T09..T22 rows. So no write path exists now.
- **Counterexample (future).** When someone binds a real adapter, a one-line CSV edit with seven rows `T09,VERIFIED,https://github.com/a/b/actions/runs/1` opens the gate. The check script and the worker both accept it.
- **Confidence.** confirmed for the checker; the exploit needs a later code change, so severity is Major, not Blocker.
- **Failed requirement.** ADR-22 / TASK-41 "gate cannot be bypassed".
- **Proposed fix.** Verify each evidence run through the GitHub API in CI (conclusion `success`, `head_sha` equal to the release commit, job names match) and publish the result as a signed or artifact-attested file; have the worker read only that artifact. Extend the CI scan to all files that can set the environment (`examples/`, `scripts/`, compose overrides, `.demo`).
- **Acceptance test.** A CSV with fabricated run URLs keeps the gate closed in CI. A fixture that enables the variable in `examples/compose.demo.yml` fails `check_write_gate.py`.

### B2-10 [Nit] Production profile inherits demo ingress and OIDC defaults

- **Evidence.** `deploy/compose/compose.yml:230` puts `caddy` in `profiles: [demo, production]`. `deploy/caddy/Caddyfile` has `auto_https off`, HTTP only, HSTS header sent over HTTP and a `/dex/*` route. `api` (`compose.yml:285-295`) defaults `RF_OIDC_CLIENT_ID: relayforge-ci`, issuer `http://localhost:8080/dex`, `RF_ALLOWED_ORIGINS` `http://localhost:8080`. There is no production override. The compose header says TLS is "configured per deployment after owner approval".
- **Confidence.** confirmed.
- **Proposed fix.** Make `RF_OIDC_*`, `RF_ALLOWED_ORIGINS` and the redirect URI required (`${VAR:?}`) outside the demo profile, and split the production Caddyfile (TLS, no `/dex`).
- **Acceptance test.** `docker compose --profile production config` fails without the OIDC variables.

### B2-11 [Nit] `DEMO_BIND` and `CADDY_BIND` accept any IPv4 address, including `0.0.0.0`

- **Evidence.** `scripts/demo/lib.sh:41` validates only the IPv4 shape. `up.sh:197-201` handles `0.0.0.0` explicitly. `compose.yml:232` binds `${CADDY_BIND:-127.0.0.1}:8080:8080`. The demo serves password login over plain HTTP, so a non-loopback bind exposes credentials in transit. Only Caddy publishes a port (`postgres`, `api`, `dex`, `temporal`, `example-*` publish nothing), and the default is localhost, so this is an opt-in.
- **Confidence.** confirmed for the validation; `demo_checks.py ports` was not in scope, so I did not check what it enforces.
- **Proposed fix.** Refuse non-loopback `DEMO_BIND` unless `DEMO_PUBLIC_URL` is `https://` and an explicit `DEMO_ALLOW_REMOTE=1` is set.
- **Acceptance test.** `DEMO_BIND=0.0.0.0` with an `http://` URL exits 1 before `docker compose up`.

### B2-12 [Nit] Demo secret files are mode 0644, including the database superuser password

- **Evidence.** `scripts/demo/up.sh:136` `chmod 0644 "$SECRETS_DIR"/*` covers `pg_admin`, `backup_key`, `session_signing`, `gateway_hs256`, `dex_config.yaml`. The 0700 directory (`up.sh:123`) and the gitignored `.demo/` (`.gitignore:46`) limit host exposure. No secret is committed (`git ls-files` shows only templates and generators).
- **Confidence.** confirmed.
- **Proposed fix.** Use a shared group with 0640 per uid, or mount only the files each service needs with ownership of that uid.
- **Acceptance test.** `stat` of `pg_admin` shows no world-read bit.

### B2-13 [Nit] Separation of duties covers maker/checker and scoped roles only

- **Evidence.** `application/provisioning/roles.py:145-148` separates `operator` and `reviewer` only, and `service.py:72-73` adds scoped roles. `integration_engineer` can be combined with `reviewer` or `operator` through `ensure-member`. `demo-users.txt` (`up.sh:143-146`) holds all six passwords for one local person. The database check `0004_hardening.sql:126-128` correctly rejects approvals where the actor equals the maker, so the approval path is safe, but the contract author who also holds `approval:decide` decides approvals under a policy they wrote.
- **Confidence.** confirmed.
- **Proposed fix.** Add `integration_engineer` to the separated set against `reviewer`, and state in `demo-provisioning-decisions.md` that the demo separates principals, not people.
- **Acceptance test.** `ensure-member --role reviewer` for a principal that holds `integration_engineer` is refused with `SEPARATION_OF_DUTIES`.

### B2-14 [Nit] Scoped identities are only partly short-lived

- **Evidence.** `infrastructure/provisioning/repository.py:205-220` leaves the scoped membership `ACTIVE` with no expiry. Only grants expire. Grants accumulate for each new resource ID (`:231-236`). `infrastructure/identity/sessions.py:206-214` lists permissions without their resource scope, so `/v1/me` shows `contract:publish` with no mention that it covers one contract. A reused principal that is expired still blocks the ordinary roles (fail-safe).
- **Confidence.** confirmed.
- **Proposed fix.** Revoke the membership when the last scoped grant expires, or add `expires_at` to memberships. Return `resource_id` with each permission in `/v1/me`.
- **Acceptance test.** After the TTL, `memberships.status` is not `ACTIVE` for the scoped principal.

### B2-15 [Nit] Policy model lets an ALLOW rule omit `modes` and `effects`

- **Evidence.** `domain/policy/model.py:107-110` requires explicit `capabilities`, `destinations` and `data_classes` for ALLOW and APPROVAL, not `modes` or `effects`. An ALLOW rule on a capability ID therefore matches `LIVE` mode and `WRITE` effect. The structural deny (`domain/policy/evaluator.py:29`) covers `SHADOW` and `DRY_RUN` only. The write path is unregistered, so no exploit exists now. Separately, `infrastructure/policy/evaluator.py:262-289` reads `resource_tenant` from the capability row that was joined on the same tenant, so `POL-SYS-002` can never fire there.
- **Confidence.** confirmed.
- **Proposed fix.** Require `effects` and `modes` on ALLOW rules, or default them to `READ` and `SHADOW`. Drop or document the tautological tenant check.
- **Acceptance test.** Constructing an ALLOW rule without `effects` raises. A stored rule without them evaluates to default deny.

### B2-16 [Nit] Governance records are stale

- **Evidence.** `docs/operations/OWNER_ACTIONS.md:17` says "Implementation and validation pending" for a merged implementation. `docs/governance/demo-provisioning-decisions.md:3` says `Status: OPEN`. This hides which approvals still apply (relates to B2-06).
- **Confidence.** confirmed.
- **Proposed fix.** Update both records with the real state and the date.

---

## Checked, no finding

- **Scoped role grants.** `application/provisioning/roles.py:85-132` has no wildcard, no `membership:*`, `grant:*`, `workspace:write`, `ops:*` or `audit:export`. `has_permission` (`infrastructure/db/mutations.py:69-83`) lets a resource-bound grant satisfy only a check with the same resource ID and expiry in the future. A list or `None`-resource check is satisfied only by a tenant-wide grant. `GrantStore.create_grant` (`grant_store.py:97`) limits a grantor to permissions it holds tenant-wide. `eval:run` is checked with the dataset ID (`eval_api_store.py:371`), `activation:publish` with the contract ID (`activation_api_store.py:218-222`), `contract:publish` with the contract ID. An unknown revision gives `None` and falls back to tenant-wide only.
- **Provisioner identity and issuer.** Issuer `relayforge:provisioning` is not an OIDC issuer, and the API verifies one configured issuer (`infrastructure/identity/jwks.py:186-194`). Email is never matched. Provisioning into a workspace not created by provisioning is refused (`repository.py:295-308`).
- **Session and CSRF.** `__Host-` cookies, `Secure`, `HttpOnly` session, `SameSite=Lax`/`Strict`, hashed tokens, idle and absolute limits, revocation on logout and workspace switch, state/nonce/PKCE with a signed login cookie, Origin/Referer allowlist for cookie mutations, `access_log=False`, no token in URL (`api/auth/router.py`, `infrastructure/identity/sessions.py`, `entrypoints/api.py:347`). Bearer calls resolve the workspace only among active memberships.
- **RLS in `0004_hardening.sql`.** `budget_reservations` and `recovery_mode_events` have `ENABLE` and `FORCE` RLS. The `identity_lookup` policies match only non-empty settings. The approval guard requires a human actor different from the maker for `APPROVED` and `REJECTED` and blocks `rf_worker` from deciding.
- **Forge.** The registry registers `READ` descriptors only (`forge/registry.py:54`), looks up per tenant, evaluates default-deny policy, and filters output before returning. The file adapter walks with `O_NOFOLLOW` and rejects traversal. The egress policy resolves, checks every answer, and denies link-local, loopback and private ranges unless allowed.
- **Network exposure.** In `deploy/compose/compose.yml` only `caddy` has `ports`, bound to `${CADDY_BIND:-127.0.0.1}`. Other networks are `internal`. Secrets come from files under a gitignored directory; no secret value is committed.

## Open question (not counted, confidence only possible)

`infrastructure/provisioning/repository.py:49-56` proves "workspace provisioned by CI" with a `security_audit_events` row (`event_type='provisioning.workspace_created'`, `reason_code='ci'`). `rf_api` also writes that table (`infrastructure/identity/sessions.py:119-126`). If `rf_api` can insert an arbitrary `event_type` there, the proof can be forged, although the provisioner principal row (`repository.py:52`) that `rf_api` cannot create still has to exist. To settle it, read the grants of `rf_api` on `security_audit_events` in `0003_rls.sql`. B2-09 is intentionally unused.

## Not reviewed

`scripts/demo/demo_checks.py`, `0003_rls.sql` grants, `forge/sql|rest|mcp` adapters and the Presidio inner filter. 
