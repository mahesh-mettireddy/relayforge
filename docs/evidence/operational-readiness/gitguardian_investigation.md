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
