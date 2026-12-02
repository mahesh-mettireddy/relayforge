-- INTERFACE REQUEST for the migration owner (RF-B09). Not a migration: backend/migrations is owned by another package.
-- The dispatch store reads this table inside every claim transaction and fails closed (RecoveryModeUnavailable)
-- while it, or the platform row, is missing. The reliability suite applies this file as rf_admin after the
-- production migrations, so the DDL below is exactly what the suite proves.
CREATE TABLE recovery_mode (
  id uuid PRIMARY KEY,
  tenant_id uuid NULL REFERENCES tenants (id),            -- NULL is the platform row
  state text NOT NULL CHECK (state IN ('NORMAL','RECONCILE_ONLY')),
  entered_at timestamptz NULL, entered_by text NULL, backup_id text NULL, reason text NULL,
  left_at timestamptz NULL, left_authorized_by text NULL, report_sha256 bytea NULL,
  revision bigint NOT NULL DEFAULT 1 CHECK (revision >= 1),
  updated_at timestamptz NOT NULL DEFAULT now(),
  CHECK ((state = 'RECONCILE_ONLY') = (entered_at IS NOT NULL AND entered_by IS NOT NULL AND backup_id IS NOT NULL)));
CREATE UNIQUE INDEX recovery_mode_platform_uq ON recovery_mode ((true)) WHERE tenant_id IS NULL;
CREATE UNIQUE INDEX recovery_mode_tenant_uq ON recovery_mode (tenant_id) WHERE tenant_id IS NOT NULL;
INSERT INTO recovery_mode (id, tenant_id, state) VALUES (gen_random_uuid(), NULL, 'NORMAL');
-- No row level security: the table holds no tenant data and the worker must read the platform row.
GRANT SELECT ON recovery_mode TO rf_worker, rf_api, rf_relay;
GRANT SELECT, INSERT, UPDATE ON recovery_mode TO rf_admin;
