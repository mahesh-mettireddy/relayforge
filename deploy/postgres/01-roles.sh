#!/bin/sh
# One-time init: three databases (rf_admin, the bootstrap superuser, owns relayforge and runs migrations) and separate least-privilege login roles (D-A06, D-A17).
# Passwords are read from mounted secret files and never echoed. Fine-grained grants and RLS: TASK-18.
set -eu
pw() { cat "/run/secrets/$1"; }
psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname postgres \
  -v pg_api="$(pw pg_api)" -v pg_worker="$(pw pg_worker)" -v pg_relay="$(pw pg_relay)" \
  -v pg_grader="$(pw pg_grader)" -v pg_backup="$(pw pg_backup)" -v pg_temporal="$(pw pg_temporal)" \
  -v pg_temporal_schema="$(pw pg_temporal_schema)" <<'SQL'
CREATE ROLE rf_api LOGIN PASSWORD :'pg_api';
CREATE ROLE rf_worker LOGIN PASSWORD :'pg_worker';
CREATE ROLE rf_relay LOGIN PASSWORD :'pg_relay';
CREATE ROLE rf_grader LOGIN PASSWORD :'pg_grader';
-- rf_backup (DATA-ROL-01): read-only with BYPASSRLS; only a superuser can grant BYPASSRLS, so it is made here.
-- Table SELECT is granted by migration 0003 when the role exists.
CREATE ROLE rf_backup LOGIN NOSUPERUSER BYPASSRLS PASSWORD :'pg_backup';
CREATE ROLE temporal LOGIN PASSWORD :'pg_temporal';
CREATE ROLE temporal_schema LOGIN PASSWORD :'pg_temporal_schema';
CREATE DATABASE relayforge;
CREATE DATABASE temporal OWNER temporal_schema;
CREATE DATABASE temporal_visibility OWNER temporal_schema;
REVOKE ALL ON DATABASE relayforge FROM PUBLIC;
REVOKE ALL ON DATABASE temporal FROM PUBLIC;
REVOKE ALL ON DATABASE temporal_visibility FROM PUBLIC;
GRANT CONNECT ON DATABASE relayforge TO rf_api, rf_worker, rf_relay, rf_grader, rf_backup;
GRANT CONNECT ON DATABASE temporal, temporal_visibility TO temporal, temporal_schema;
SQL

# Temporal tables are created by temporal_schema; the server role gets DML only.
for db in temporal temporal_visibility; do
  psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$db" <<'SQL'
GRANT USAGE ON SCHEMA public TO temporal;
ALTER DEFAULT PRIVILEGES FOR ROLE temporal_schema IN SCHEMA public GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO temporal;
ALTER DEFAULT PRIVILEGES FOR ROLE temporal_schema IN SCHEMA public GRANT USAGE, SELECT ON SEQUENCES TO temporal;
SQL
done
