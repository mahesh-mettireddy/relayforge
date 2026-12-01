#!/usr/bin/env bash
# Creates throwaway, per-run secret files for the CI Compose stack under .ci-secrets/ (gitignored).
# Values are random and never printed. Nothing here is a real credential.
set -euo pipefail
umask 077
d=.ci-secrets
mkdir -p "$d"
for n in pg_admin pg_api pg_worker pg_relay pg_grader pg_temporal pg_temporal_schema \
         gateway_hs256 session_signing dex_operator dex_reviewer dex_admin; do
  head -c 32 /dev/urandom | base64 | tr -d '\n=+/' >"$d/$n"
done
echo "created $(ls "$d" | wc -l) throwaway secret files"
