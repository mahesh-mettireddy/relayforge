# Runbook index (TASK-50)

Procedures for operating RelayForge. They follow `docs/DEPLOYMENT.md` section 12 (DEP-RB-01 to DEP-RB-06) and were checked statically against `deploy/compose/compose.yml`. Every runbook has the sections Preconditions, Commands, Expected, Verification, Recovery, Known limitations and Exercised. A runbook is called verified only when its Exercised section says YES and links to evidence. No runbook below is exercised yet.

Check the set with `python scripts/ops/check_runbooks.py`. It checks sections, the Exercised rule, that referenced paths exist, that compose services and profiles exist, and that no capacity, uptime or RTO figure is stated.

Important: the `api`, `relay` and `worker` entry points are placeholders at the time of writing, and the compose `migrate` service has no database DSN. Several runbooks therefore describe steps that cannot run yet. Each says so under Known limitations.

| Topic | Runbook | Exercised |
|---|---|---|
| Install | [INSTALL.md](INSTALL.md) | NO |
| Configuration and secrets | [CONFIG_SECRETS.md](CONFIG_SECRETS.md) | NO |
| Application migrations | [MIGRATIONS.md](MIGRATIONS.md) | NO |
| Temporal schema init | [TEMPORAL_SCHEMA_INIT.md](TEMPORAL_SCHEMA_INIT.md) | NO |
| Demo initialisation | [DEMO_INIT.md](DEMO_INIT.md) | NO |
| Startup and health | [STARTUP_HEALTH.md](STARTUP_HEALTH.md) | NO |
| OIDC and Dex | [OIDC_DEX.md](OIDC_DEX.md) | NO |
| Connector registration | [CONNECTOR_REGISTRATION.md](CONNECTOR_REGISTRATION.md) | NO |
| Model provider | [MODEL_PROVIDER.md](MODEL_PROVIDER.md) | NO |
| Secret rotation | [SECRET_ROTATION.md](SECRET_ROTATION.md) | NO |
| Worker restart and workflow recovery | [WORKER_RESTART_RECOVERY.md](WORKER_RESTART_RECOVERY.md) | NO |
| Temporal worker upgrade | [TEMPORAL_WORKER_UPGRADE.md](TEMPORAL_WORKER_UPGRADE.md) | NO |
| Backup and restore | [BACKUP_RESTORE.md](BACKUP_RESTORE.md) | NO |
| Reconciliation | [RECONCILIATION.md](RECONCILIATION.md) | NO |
| Roll forward and rollback | [ROLL_FORWARD_ROLLBACK.md](ROLL_FORWARD_ROLLBACK.md) | NO |
| Retention and erasure | [RETENTION_ERASURE.md](RETENTION_ERASURE.md) | NO |
| Observability degradation | [OBSERVABILITY_DEGRADATION.md](OBSERVABILITY_DEGRADATION.md) | NO |
| Capacity limits | [CAPACITY_LIMITS.md](CAPACITY_LIMITS.md) | NO |
| Incident response | [INCIDENT_RESPONSE.md](INCIDENT_RESPONSE.md) | NO |
| Safe demo reset | [DEMO_RESET.md](DEMO_RESET.md) | NO |

Related runbooks from the backup and restore work, which keep their own format: [RESTORE_RECONCILE_ONLY.md](RESTORE_RECONCILE_ONLY.md), [BACKUP_OFFHOST_COPY.md](../operations/BACKUP_OFFHOST_COPY.md).

Related: [deployment options](../operations/DEPLOYMENT_OPTIONS.md), [demo checklist](../operations/DEMO_CHECKLIST.md), [performance plan](../operations/PERFORMANCE_PLAN.md).
