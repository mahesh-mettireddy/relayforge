# Off-host copy of backups (TASK-47, DEP-RB-03 step 5, DEP-21)

A backup on the database host's own disk does not survive loss of that host. Copy each completed backup set to storage that is on a different disk and a different failure domain. The destination is an owner decision and is not chosen here. No destination is configured by this repository.

## Procedure

1. Wait for `backup.py` to print `backup written to <dir>`. Do not copy a directory that has no `manifest.json`.
2. Record the manifest digest before copying: `cat <dir>/manifest.json.sha256`. Store the digest in a place separate from the backup (operations log). It is the pin for `restore.py --expected-manifest-sha256`.
3. Copy the whole directory with a tool that preserves bytes and verifies transfer (for example `rsync -a --checksum`, or an object store client with checksum verification). Copy only ciphertext. The directory contains no plaintext.
4. Verify on the destination: `sha256sum app.dump.enc` and compare with `sha256_ciphertext` in `manifest.json`. Repeat per database file.
5. Record in the operations log: backup directory name, destination, time, manifest digest, who ran it. Do not record credentials.
6. Apply the retention rule: delete the copies at `expires_utc` from the manifest (RET-08). Erased data remains in backups until then (DATA-ART-05). Restore refuses an expired backup.
7. Keep the encryption key elsewhere (see BACKUP_KEY_MANAGEMENT.md). A copy stored next to its key is not a protected copy.
8. Test: at least once per release, fetch a copy from the destination and run the restore into a scratch database (T25 drill).

## Not decided here

Destination, access control of the destination, copy schedule, and retention period (`--retention-days` has no default). These need the owner.
