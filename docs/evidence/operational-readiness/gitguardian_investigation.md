# GitGuardian investigation (FEAT-005)

No secret value appears in this document. Locations are file:line at the named commit.

## Scope and method

- Commits: `e8db44914483d14f0f995deb36389505547fbb0e` (SRE backup tooling, on `origin/feat/operational-readiness` only) and `42e4c53cdd9d63855e45c431041401765f8e444b` (TASK-18 production migrations, on `origin/chore/ci-strategy`).
- `git fetch --all`, then `git show` of both commits filtered for credential-like lines, with values not displayed.
- gitleaks 8.30.1 (`/projects/sandbox/.opsenv/gitleaks`), default rules, no allowlist, `--redact`:
  - `gitleaks git . --log-opts="--all"`: 132 commits reachable from all refs, 34 remote branches, about 8.1 MB scanned. Result: 0 findings.
  - `gitleaks dir .` over the current working tree: 0 findings.
- The gitleaks default rules did not match anything. GitGuardian's generic password detector is broader than gitleaks, so the classification below is by reading the lines, not by the gitleaks result alone. The GitGuardian alert itself (detector name, file, line) was not available in this sandbox. The owner must compare it with the table.

## Classification of credential-like literals

| Commit | Location | Kind | Class |
|--------|----------|------|-------|
| e8db449 | `tests/operations/conftest.py:14` (`PGPASS_TEXT`, a pgpass line with a fixed password) | literal password in a test fixture | synthetic test credential (most likely GitGuardian trigger) |
| e8db449 | `tests/operations/test_backup_guards.py:171,174,184` and `tests/operations/test_restore_guards.py:211,215` (same password reused in stderr and assertions) | literal password in tests | synthetic test credential |
| e8db449 | `tests/operations/test_backup_guards.py:191,193` (DSN with user and password, `password=` and `token:` pairs) | literal password in a redaction test | synthetic test credential |
| e8db449 | `tests/operations/test_backup_guards.py` redaction parametrization (`PGPASSWORD=`, `ALTER ROLE ... PASSWORD`, `-pass pass:`, pgpass line) | literal password in a redaction test | synthetic test credential |
| e8db449 | `tests/operations/test_supply_chain_checks.py:66` (`API_TOKEN=` with a short value) | placeholder | synthetic, low entropy |
| e8db449 | `tests/security/test_integrity_triggers.py:459` (`"password"` key inside a connector secret_ref test) | literal in a test | synthetic test credential |
| 42e4c53, e8db449 | `.github/workflows/ci-security.yml:84,98` and `spk-03-rls.yml:27,43`, `spk-05-connectors.yml:27,43`, `spk-06-sse.yml:27,43` (`ci-only-` plus run id and attempt) | CI service container password derived from run metadata | CI-only default, not a credential for any real system |
| 42e4c53 | `deploy/compose/compose.yml:52,74` and `deploy/postgres/01-roles.sh:10-15` | file path references and psql variables (`:'pg_api'`) | no value present |
| 42e4c53 | `tests/security/conftest.py:38` | generated with `secrets.token_urlsafe` at run time | no literal |
| any | no real credential, token, private key or API key was found in either commit | | none real |

Dev compose default: `deploy/compose/compose.yml` reads all database credentials from `/run/secrets/*`, so there is no inline compose default password in these commits.

## Changes made

Tests under `tests/operations` now generate the password per session (`EPHEMERAL_PW`, `EPHEMERAL_PW2` in `tests/operations/conftest.py`, from `secrets.token_hex`). The literal password, the DSN password and the `PGPASSWORD`, `ALTER ROLE` and `-pass pass:` samples are gone from the current tree. No allowlist or `.gitleaksignore` was added.

Not changed (outside the ownership of scripts/ops and tests/operations):
- `tests/security/test_integrity_triggers.py:459`.
- `tests/operations/test_supply_chain_checks.py:68` keeps a short placeholder value (`API_TOKEN=` low entropy) because the test checks that any non-path token value is flagged, not a generated one. It is a candidate for the same treatment if GitGuardian lists it.
- `tests/operations/test_release_gate_extension.py:63` is a fake commit id, not a credential.

History is not rewritten. The old literals stay in e8db449 and are synthetic. Closing the GitGuardian incidents as "false positive, test credential" or "revoked" is the owner action.

## Owner actions

1. Open the GitGuardian incidents for both commits, confirm each matches a row above, and resolve them as false positive (test fixture) with a note pointing at this file. Do not use a broad ignore rule.
2. If any incident detail does not match the table (different file, a key or token type), treat it as real: rotate the credential first, then report. None was seen here.
3. Decide whether GitGuardian should be scoped with a path-limited ignore for `tests/` after the generated values land. This is optional and was not done.
4. Re-run `gitleaks git . --log-opts="--all" --redact` in CI if the owner wants a recurring gate. It is not wired in by this change.

## Addendum: commits 8e149aa and b282f6a (FEAT-003b)

Both commits are on `feat/operational-readiness` (`8e149aae226f4185e2e7c245fd8fbb4c9d1269b2` and `b282f6ad0d1f3acbbd9c396f32443bed414a1fb7`). Together with the two commits above they make four SHAs. Method: `git show --stat`, then a line scan of the added lines for password, secret, token, key, bearer, hash and DSN words, with values masked in the output. `gitleaks git . --log-opts="<sha> -1" --redact` on each commit: no leaks found (about 33 KB and 99 KB scanned). As before, the GitGuardian alert itself was not visible, so the owner compares it with the table.

| Commit | Location | Kind | Class |
|--------|----------|------|-------|
| 8e149aa | `.github/workflows/ci-browser.yml:86-92` (step "Generate throwaway CI secrets and the Dex test identity") | calls `make_ci_secrets.sh` and `make_dex_identity.py`, no literal | disposable CI credential, generated at run time |
| 8e149aa | `scripts/ci/make_dex_identity.py` (new file) | random password from `secrets`, bcrypt hash computed in process, masked and passed through `GITHUB_ENV` | disposable CI credential, no literal. The only literal is the test e-mail `ci-user@example.test` (not a secret) |
| 8e149aa | `.github/workflows/ci-browser.yml:116-131` | `${E2E_PASSWORD:?}` presence checks, `--scrub-env E2E_PASSWORD`, traces and screenshots off | no value present |
| 8e149aa | `scripts/ci/check_playwright_junit.py:3` | docstring about scrubbing the password | no value present |
| 8e149aa | `tests/ci/test_stack_gates.py:72-99` | `DexIdentityTest` runs `make_dex_identity.py` and reads the generated `E2E_PASSWORD` from the env file it writes (line 95), then asserts it is never printed and not in the config | disposable CI credential, generated at run time, no literal |
| 8e149aa | `tests/integration/stack/*`, `scripts/ci/verify_stack.py`, `compose_up.py` | read the identity from the environment | no literal |
| b282f6a | `backend/migrations/sql/0004_hardening.sql`, `backup_grants.sql`, `versions/0004_hardening.py` | role and grant DDL, no `PASSWORD` clause with a value | no value present |
| b282f6a | `tests/security/test_backup_role.py:76` | role name with a random suffix and `secrets.token_urlsafe(16)` password | disposable test credential, generated at run time |
| b282f6a | `tests/security/dbseed.py:129`, `test_hardening_0004.py`, `test_integrity_triggers.py:34`, `test_budget_reservations.py`, `tests/integration/retention/*` | words such as `TOKENS`, `request_hash`, `value_hash`, `canonical_hash`, idempotency `key=` | synthetic fixture. The keyword match is a column or enum name, not a secret |
| b282f6a | `backend/src/relayforge/infrastructure/retention/jobs.py:465`, `worker/activities/run_lifecycle.py:444,446` | identifiers and SQL text containing "token" or "hash" | no value present |
| both | any private key, API key, bearer token, cloud key or DSN with an embedded password | none found | none real |

Result: no potentially valid secret in either commit. The most likely GitGuardian triggers are the `E2E_PASSWORD` and `password` keywords in `tests/ci/test_stack_gates.py` (lines 95 to 99) and `ci-browser.yml` and `make_dex_identity.py`. All are disposable CI credentials or synthetic fixtures. No literal password exists in either commit, so no code change was needed.

Classification summary for all four SHAs: synthetic fixture (e8db449, b282f6a), disposable CI credential (42e4c53, 8e149aa, b282f6a), potentially valid secret (none). Owner actions 1 to 4 above apply unchanged to the two new commits. History was not rewritten and no alert was dismissed.
