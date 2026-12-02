# Operational readiness corrections: independent re-review (v2)

Reviewed commit: `6b97652ab888dcaef7447a32abf434bc65aadedd` on `feat/operational-readiness`, diffed against `origin/chore/ci-strategy`. Reviewer: fresh-context sub-agent. No session id is available to this reviewer, so none is recorded. Working tree was clean.

The corrections made after the round A reviews (commits `d7a393e`, `6b97652`) are real and tested. Every test named in `REVIEW_RESPONSE.md` exists. `python -m pytest tests/operations tests/ci -q` with `RF_PG_BIN` set gave 264 passed, 1 skipped, which matches the stated count. `check_runbooks.py` and `check_docs.py` report 0 findings. The branch adds 77 files and modifies or deletes none. Every added path is inside the permitted set: `scripts/ops`, `tests/operations`, `docs/operations`, `docs/runbooks`, `docs/evidence/operational-readiness`, new files in `docs/reviews`, `README.md` and `THIRD_PARTY_NOTICES.md`. The documents do not claim verification that was not done. The encrypted round trip, `postgres:16.6`, the Temporal restore, the CI patch and the reconcile-only mode are all stated as unverified.

Watch for: (1) the openssl round trip is still skipped here (`SKIPPED_NO_OPENSSL`), so the HMAC path is tested only against a stubbed encryptor (likely, see details). (2) `expire_backups.py` trusts the unauthenticated manifest (possible, low). (3) The reopen gate is advisory only, as the docs say.

**Verdict**: APPROVED

## High-level view

The restore and backup safeguards hold up against casual bypass. The destructive acknowledgement, protected database names, source-name refusal, non-empty target refusal, repository and ephemeral path refusal, key-file permission checks and expiry refusal are all enforced in code and by tests. The only CLI switch that weakens a guard is `--allow-unpinned-manifest`, which drops the off-host digest pin, and the HMAC over the manifest still applies for the real cipher. The test-only cipher cannot be produced or accepted from either CLI.

Manifest authentication is the main correction from round A. The manifest carries ciphertext checksums and `expires_utc`, and an HMAC keyed from the backup key now covers it. Extending expiry and recomputing the sha256 sidecar no longer works without the key. The dump itself is still unauthenticated CBC, but its checksum sits inside the authenticated manifest.

The reopen gate enforces nothing and the expiry tool is unscheduled, and the documents say so.

<details>
<summary>Issues (5)</summary>

1. **No failing test for the rf_backup sequence-grant gap** (confirmed) — add the `tests/security` test requested in `INTEGRATION_FINDINGS.md` B-01.
2. **HMAC path unexercised with real openssl** (likely) — the only test with the real cipher is skipped in this sandbox. Run it once where `openssl` exists before relying on `manifest.json.hmac` in a drill.
3. **Expiry tool reads an unauthenticated manifest** (possible) — `expire_backups.py` decides deletion from `manifest.json` without the sidecar or HMAC. Someone able to edit the manifest can already delete the set, so the impact is low. Consider checking the sidecar digest before deleting.
4. **Unpinned manifest flag** (possible) — `--allow-unpinned-manifest` is a plain CLI flag. The HMAC covers the real cipher, so the effect is small. Keep the runbook wording that restricts it to drills.
5. **Quiesce and partial sets only produce notes at restore** (confirmed, disclosed) — restore proceeds on a partial or unquiesced set and prints a note. This is a documented decision in `REVIEW_RESPONSE.md` C-10. No action is needed beyond keeping the runbook step.

</details>

<details>
<summary>Details</summary>

### Manifest authentication and the pin

`restore.py` loads the manifest through `load_manifest`, which now refuses a missing `manifest.json.sha256`. It then requires `--expected-manifest-sha256` unless `--allow-unpinned-manifest` is passed. For the openssl cipher it calls `verify_manifest_mac` before decrypting, and the HMAC compare is constant time. The MAC key is `sha256("rf-manifest-mac-v1\0" || key file)`, which keeps it distinct from the AES passphrase use of the same file. The cipher value inside the manifest is attacker-editable, but changing it to `none-test-only` leads to a refusal because no CLI path sets `allow_test_cipher`. Changing it to anything else is refused as unknown. A downgrade to skip the MAC is therefore not available from the CLI.

Order of checks has one soft spot. Expiry, ciphertext checksum and Alembic checks run on manifest content before the MAC is verified. These only reject, so a forged manifest cannot gain anything from them, but error messages can come from unauthenticated data. Not blocking.

The HMAC test (`test_extended_expiry_with_sidecar_recomputed_fails_authentication`) and the missing-MAC test exist and pass. The real-openssl round trip is the one skipped test, so the interaction of `OpenSSLEncryptor` with the MAC path is exercised only through a stub (likely, not traced against a real binary).

### Target database and role guards

The target must be a plain identifier, not one of `postgres`, `template0`, `template1`, and not the source name in the manifest. An existing target must be empty across relations, extra schemas, functions, enum, domain, range and multirange types, large objects and non-`plpgsql` extensions. When the second count query returns nothing, restore refuses. The real PostgreSQL test covers function, enum and large object cases. The role preflight runs before `CREATE DATABASE` and the database is created `OWNER rf_admin`.

Restore deliberately still accepts `postgres`, `rf_admin` and `temporal_schema`. The reasoning in `REVIEW_RESPONSE.md` C-13 matches the code comments in `ops_common.py`, and a real PostgreSQL test restores as `postgres`. Backups refuse the owner, service, superuser and live Temporal roles, and additionally require the role to be non-superuser and to own no objects.

### Plaintext staging and credentials

Plaintext dumps go to a `mkdtemp` directory (0700) that is refused if it falls inside the backup target or repository, and is removed in `finally`. A SIGKILL can leave `rf-ops-staging-*` under `TMPDIR`. This is disclosed in `BACKUP_RESTORE.md`. Child stderr goes through `safe_stderr`, which drops DETAIL, CONTEXT and STATEMENT lines. One path does not: the openssl failure message in `OpenSSLEncryptor._go` uses `redact` only, not `safe_stderr`. openssl does not echo data rows, so this is cosmetic. Password files are checked for type, location and mode, and network hosts default to `sslmode=verify-full`.

### Reopen gate and expiry tool

`reopen_gate.py` validates report structure, the backup id and database name, the report hash and timestamps. Its docstring, output and `T25_RECOVERY_DRILL.md` say it is advisory and that the reconcile-only mode does not exist. That matches the code. It does not verify the manifest MAC, which is acceptable for an advisory record check.

`expire_backups.py` is a dry run by default. It matches only `rfbackup_<timestamp>` directories, skips symlinks, never deletes a set with an unreadable manifest, and refuses repository and ephemeral roots. It reads `expires_utc` from the manifest without checking the sidecar or HMAC. Nothing schedules it, and `REVIEW_RESPONSE.md` says so (RET-09 stays unmet).

### Recording test for the rf_backup grant gap

`test_grants_as_migrated_decide_whether_rf_backup_can_dump` passes whether or not the sequence-grant defect exists. This is disclosed in `REVIEW_RESPONSE.md` (C-04), and the failing test is requested for `tests/security`. Until it exists, nothing in CI fails on that defect (confirmed).

</details>

<details>
<summary>File map</summary>

Full diff: `git diff origin/chore/ci-strategy` on commit `6b97652`.

- `scripts/ops/backup.py`, `restore.py`, `ops_common.py`: backup and restore tooling with manifest MAC, staging, role and path guards.
- `scripts/ops/expire_backups.py`, `reopen_gate.py`, `reconcile_sql.py`, `release_gate_extension.py`, `check_runbooks.py`: expiry, advisory gate, post-restore checks, gate review, runbook checker.
- `scripts/ops/bench/`, `scripts/ops/supply_chain/`: benchmark and supply-chain tools.
- `tests/operations/`: 11 test modules, including the real PostgreSQL round trip.
- `docs/operations/`: plan, role audit, drill plan, CI patch, `REVIEW_RESPONSE.md`, `INTEGRATION_FINDINGS.md`.
- `docs/runbooks/`: 22 runbooks.
- `docs/evidence/operational-readiness/`: baseline, backup and restore evidence, supply chain.
- `docs/reviews/operational-readiness/`: round A reviews and this review.
- `README.md`, `THIRD_PARTY_NOTICES.md`: new root files.

</details>
