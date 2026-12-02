-- Creates the physically read-only role used by RelayForge read capabilities (D-A21, INV-14).
-- The password is read from a secret file at run time, never stored in the repository:
--   psql -f roles.sql                          reads $EXAMPLE_PG_READER_FILE (default /run/secrets/example_pg_reader)
--   psql -v reader_password=... -f roles.sql   overrides it (tests only)
\if :{?reader_password}
\else
\set reader_password `cat "${EXAMPLE_PG_READER_FILE:-/run/secrets/example_pg_reader}"`
\endif
CREATE ROLE example_reader LOGIN PASSWORD :'reader_password'
    NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT NOREPLICATION CONNECTION LIMIT 10;
REVOKE ALL ON SCHEMA public FROM PUBLIC;
GRANT USAGE ON SCHEMA public TO example_reader;
GRANT SELECT ON settlement_ledger_v TO example_reader;
ALTER ROLE example_reader SET default_transaction_read_only = on;
ALTER ROLE example_reader SET statement_timeout = '5s';
