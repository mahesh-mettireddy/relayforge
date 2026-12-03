# Backup encryption and key management (TASK-47, DEP-21, RET-09)

## Scheme

`scripts/ops/backup.py` encrypts each dump with `openssl enc -aes-256-cbc -pbkdf2 -iter 600000 -salt -pass file:<key file>`. The manifest records the cipher name `openssl-aes-256-cbc-pbkdf2`, the SHA-256 of the plaintext dump and the SHA-256 of the ciphertext.

- The key is a file, passed by path. It is never put on a command line, in an environment variable or in the manifest.
- CBC is not authenticated. Integrity comes from the two checksums and from the manifest digest. Pin the manifest digest off-host (`manifest.json.sha256`, and `--expected-manifest-sha256` at restore) so a tampered manifest is detected.
- `openssl` must be installed on the backup and restore hosts. If it is missing, the backup is refused and the partial set is removed. There is no unencrypted mode. A test-only cipher exists in the code for the PostgreSQL round-trip test and restore refuses it by default.
- `age` is not implemented. If the owner prefers it, add an `Encryptor` subclass in `scripts/ops/ops_common.py`.

## Key rules the tool enforces

The key file must exist, be a regular file, be at least 32 bytes, have no group or other permission bits (mode 0600), and live outside the repository and outside the backup output directory.

## Key management procedure (owner decisions marked)

1. Generate on a trusted host: `umask 077; head -c 48 /dev/urandom | base64 > backup.key`. Do not generate it on the database host.
2. Store the key in a secret store or password manager that is not on the same disk or account as the backups. At least two custodians (owner decision: who).
3. Mount it read-only into the backup job only. Never into services.
4. Rotation (owner decision: interval). A new key applies to new backups only. Keep each old key until every backup encrypted with it has expired (`expires_utc` in the manifest). Record key identifier to backup set in the operations log. Do not store the key identifier inside the key file.
5. Loss of the key means loss of the backups. Test decryption of the newest backup after every rotation: run the restore into a scratch database.
6. Revoke: if a key leaks, treat all backups under it as exposed, re-encrypt or destroy them, rotate, and follow DEP-RB-06 for credentials.
7. Never paste the key, the password file or a dump into tickets, chat or logs. The tools print only paths.

## Output location rules

Backups go to a durable directory outside the repository. The tool refuses paths inside the repository or any git work tree, paths under `/tmp`, `/var/tmp`, `/dev/shm`, `/run`, and any path on a `tmpfs`, `ramfs` or `devtmpfs` mount. On Compose, use the `backup` volume or a host path. Container overlay filesystems cannot be recognised as ephemeral by the tool, so the operator must mount a real volume.

Files are written with mode 0600 in a 0700 directory named `rfbackup_<UTC timestamp>`. An existing directory is never reused. A plaintext staging file exists briefly inside that directory during encryption and is deleted in all cases, including failure.

## Manifest sensitivity

The manifest holds tenant UUIDs, per-tenant row counts and sequence watermarks. It holds no credentials, host names or user names. Treat it as internal, not public.
