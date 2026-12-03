### 5. Health, readiness and restart policy

Health follows D-A10. Liveness checks only the process. Each readiness check covers only the dependencies that service cannot work without, so that one failed dependency does not stop unrelated work.

| Service | Liveness | Readiness | Restart policy | Depends on |
|---|---|---|---|---|
| postgres | Process check | Database accepts connections (the image's own readiness tool) | `unless-stopped` | none |
| migrate | none | Exits 0 | `no` | postgres healthy |
| temporal-schema | none | Exits 0 | `no` | postgres healthy |
| temporal | Process check | Cluster health check using the pinned release's own tool (identify in SPK-02) | `unless-stopped` | postgres healthy, `temporal-schema` completed successfully |
| api | `GET /health/live` (process only) | `GET /health/ready`: application database reachable and schema version compatible. Nothing else. No secrets in output. The API never calls Temporal, so Temporal state is not part of its readiness | `unless-stopped` | migrate completed successfully, postgres healthy |
| relay | Internal heartbeat or process check | Application database reachable (outbox) and Temporal reachable | `unless-stopped` | migrate completed, temporal healthy |
| worker | Process check | Connected to Temporal and the application database, privacy components loaded: the configured spaCy model is an installed package, otherwise not ready (fail closed, D-A05) | `unless-stopped` | migrate completed, temporal healthy. NOT gateway (D-A10) |
| gateway | Process check | Schema loaded and configuration parsed. Reports `model_available=false` when no provider key is configured and stays live and ready. A readiness check MUST NOT spend provider tokens | `unless-stopped` | none |
| egress-proxy | Process check | Accepts proxy connections | `unless-stopped` | none |
| dex | Process check | Serves its discovery document and key set | `unless-stopped` | none |
| caddy | Process check | Upstream api ready | `unless-stopped` | api healthy |
| otel-collector | Process check | Health endpoint if the image provides one | `unless-stopped` | none |
| example-tickets, example-postgres, example-mcp | Process check | Service ready | `no` in test, `unless-stopped` in demo | none |

Rules:

- Health checks use `depends_on` with health and completion conditions. Compose v5.7.0 on the host supports the Compose Specification, but support for each condition MUST be confirmed in SPK-08 step 1 before the file relies on it.
- A readiness failure MUST NOT be hidden by a restart loop. Repeated restarts MUST be visible in the Operations view and in `docker inspect` counts (SPK-08).
- The worker treats the gateway as a runtime dependency with a circuit breaker. When no provider key is configured, model activities fail with the typed failure `MODEL_UNAVAILABLE`, never with fake output, and deterministic steps keep running. The clean-clone smoke job (T26) has no provider key and MUST still reach all services ready, run the deterministic steps and report the model steps as SKIPPED with that typed reason.
- When Temporal is down the API stays ready and run reads, the approvals inbox and SSE keep working from the Run Store, while the outbox accumulates commands (HLD section 9).
- Graceful shutdown: `stop_grace_period` is set so workers can finish or hand back work (NFR-38).
- `restart: always` MUST NOT be used for the migration or the schema job.

#### DEP-RB-03 Backup and restore (application DB and Temporal DB)

Purpose: recover from data loss with a consistent state and reconcile with the outside world before resuming (DEP-21, T25, H§15 recovery runbook).

Facts: the application database and the Temporal databases are separate. A backup of one is not a point-in-time match of the other. External systems keep changing independently. After a restore, state in the three places can disagree, so reconciliation comes before resume.

Backup procedure:

1. Use the dedicated backup role (`rf_backup`, DATA-ROL-01 in [DATA_MODEL.md](DATA_MODEL.md)): read-only plus `BYPASSRLS`. `pg_dump` sets row security off by default and errors on tables with forced row-level security for a role that cannot bypass it. Adding `--enable-row-security` would instead dump zero rows, because no tenant is set, so a dump MUST be followed by the per-tenant row-count check in step 4. Do not use the owner or application role.
2. Quiesce for a consistent pair: stop admission at the proxy or put the API in a maintenance mode, stop the `relay`, and let in-flight activities finish or stop the `worker` after a bounded drain. This shortens, but does not remove, divergence from external systems.
3. Dump the application database, then the Temporal persistence and visibility databases, in a single window, and record the start and end times and the outbox and event sequence watermarks at that time:
   ```powershell
   docker compose exec postgres pg_dump --format=custom --username=<backup_role> --dbname=<app_db> --file=/backup/app_<timestamp>.dump
   docker compose exec postgres pg_dump --format=custom --username=<backup_role> --dbname=<temporal_db> --file=/backup/temporal_<timestamp>.dump
   docker compose exec postgres pg_dump --format=custom --username=<backup_role> --dbname=<temporal_visibility_db> --file=/backup/temporal_vis_<timestamp>.dump
   ```
   Credentials come from secret files, not from the command line history.
4. Record a checksum for each file, the application release version, the Temporal server version, the schema versions and the per-tenant row counts of the application dump in a manifest next to the backups. Write the dump files to the `backup` volume (or a host path outside the repository), not to the container filesystem.
5. Encrypt the backups and copy them off the host to storage that is not on the same disk (DEP-21, RET-09). Record where.
6. Restart the services that were stopped. Reopen admission.
7. Backup retention and expiry follow the retention policy (RET-08). Document that erased data remains in backups until expiry.

Restore procedure:

1. Stop all application services (api, relay, worker, gateway). Keep the proxy in maintenance mode. Keep the databases up.
2. Restore into fresh, empty databases (or after taking a fresh backup of the damaged state for forensics). Never restore over the only copy.
   ```powershell
   docker compose exec postgres pg_restore --clean --if-exists --username=<restore_role> --dbname=<app_db> /backup/app_<timestamp>.dump
   ```
   Do the same for the Temporal databases. Recreate roles and grants from the migration tooling, not from the dump alone, and check RLS is enabled and forced. Compare the per-tenant row counts with the manifest.
3. Check schema versions against the manifest and start only the `migrate` job (and `temporal-schema` if the Temporal release requires it) if the release version requires it.
4. Do NOT start the relay, the API or a full worker yet. Reconcile first, in reconcile-only mode:
   - Start `temporal`, then one `worker` configured to serve only the `rf-workflow` and `rf-read` task queues. The `rf-write` and `rf-model` queues have no worker, so no write or model activity can run. A restored workflow that reaches one waits there. `relay` and `api` stay stopped and admission stays closed. The `ReconciliationWorkflow` runs on this worker and uses only read capabilities and read secret references. The configuration switch is defined in the LLD, and SPK-02 and T25 confirm that no write adapter call is possible in this mode.
   - a. Erasure (RET-10): replaying the erasure log automatically is P1. For P0, re-run the documented erasure procedure manually for erasure requests recorded after the backup time, and record this. Until then data erased after the backup can reappear. This is a documented limitation.
   - b. List every action intent in a non-final state (`INTENT_RECORDED`, `DISPATCHING`, `OUTCOME_UNKNOWN`) and every run in `NEEDS_RECONCILIATION` or with an open dispatch claim.
   - c. For each, read the actual external state through the independent read capability (the verification capability declared in the write capability descriptor) and record verified success, verified no effect, or leave it unresolved and quarantined. Do not mark success without evidence (INV-12). Do not retry a non-idempotent unknown write automatically (INV-13). A manual attestation never completes a run (D-A23).
   - d. Compare application run state against Temporal workflow state. Runs that exist in the application database but not in Temporal, or the reverse, are listed for the reconciliation workflow to resolve under bounded supervision.
   - e. Verify policy versions, activation fingerprints and revocation epoch are current. Revoke activations that no longer match. Check the event projection against persisted events and rebuild if needed.
   - f. Check that outbox rows already delivered before the backup are not delivered a second time without dedupe (command ID dedupe is the protection, T15).
   - g. Record the reconciliation report. Do not continue before it exists.
5. Start the remaining services in this order: relay, then the worker with all five task queues (writes and model calls enabled), then gateway, then api, then caddy. Keep admission closed until health and a smoke journey pass.
6. Reopen admission. Record the restore time, the data loss window (between the backup time and the failure time), the reconciliation results and the unresolved items.
Verification: T25 exercises this on a disposable stack. It restores a backup taken with an intent in DISPATCHING and asserts that the write adapter call counter stays zero until the reconciliation report is recorded and step 5 starts the full worker. The restore drill result is the only basis for any RTO or RPO statement (NFR-16). No RTO or RPO is claimed here.

#### DEP-RB-05 Incident triage

Purpose: a first-response sequence. It does not diagnose causes by itself.

1. Contain first. If any sign of unauthorized access, data leak or runaway writes: pause admission, revoke affected activations and capabilities through the audited administrative commands, and stop the relevant worker. Safety before service.
2. Check the basics: container states and restart counts, `GET /health/ready`, Operations view (queue backlog, error rate, circuit states, active runs, approval wait).
   ```powershell
   docker compose ps
   docker stats --no-stream
   docker inspect --format "{{.Name}} OOMKilled={{.State.OOMKilled}} Restarts={{.RestartCount}}" (docker ps -q)
   ```
3. Classify by symptom:
   - API errors 503 or 429: database availability, connection pool, quotas, queue depth.
   - Runs not progressing: Temporal reachable, worker up, task queue backlog, outbox delivery lag, relay running and the reconciliation Schedule firing on time.
   - Model failures: provider status, rate limits, circuit breaker state, budget exhaustion.
   - Connector failures: adapter circuit state, credential or network change, schema drift (activation stale).
   - Unknown outcomes: list `NEEDS_RECONCILIATION` actions and their age.
   - Audit write failures: writes are blocked by design. Fix the database path, not the audit.
   - Telemetry gaps: collector status. This does not affect business truth.
4. Never force an unknown outcome to success. Use authenticated reconcile actions with evidence, or manual attestation recorded as such (H§9).
5. Do not paste secrets, prompts or raw data into incident notes. Use IDs.
6. Record timeline, actions, decision and follow-ups. Capture which runs were affected using IDs from the audit view.
7. After recovery, trigger one reconciliation sweep (the `ReconciliationWorkflow` through its Temporal Schedule) and check the count of unresolved effects returns to a known value.

Alert thresholds are "to be set after measurement" (DEP-22).


_Source: docs/DEPLOYMENT.md._
