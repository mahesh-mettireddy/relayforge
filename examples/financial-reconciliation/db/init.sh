#!/bin/sh
# Runs once on first start of the example-postgres container (docker-entrypoint-initdb.d).
# POSTGRES_USER and POSTGRES_DB come from the container environment.
set -eu
psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" \
  -f /example/db/schema.sql -f /example/db/seed.sql -f /example/db/roles.sql
