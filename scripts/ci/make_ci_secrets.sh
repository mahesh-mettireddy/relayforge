#!/usr/bin/env bash
# Creates throwaway, per-run secret files for the CI Compose stack under .ci-secrets/ (gitignored).
# Values are random and never printed. Nothing here is a real credential.
set -euo pipefail
callback=${RF_OIDC_REDIRECT_URI:-http://localhost:8080/auth/callback}
case "$callback" in
  http://localhost:8080/auth/callback|"http://localhost:8080/auth/callback?workspace=ci-workspace") ;;
  *) echo "unsupported CI OIDC callback" >&2; exit 2 ;;
esac
umask 077
d=.ci-secrets
mkdir -p "$d"
for n in pg_admin pg_api pg_worker pg_relay pg_grader pg_backup pg_temporal pg_temporal_schema backup_key \
         gateway_hs256 session_signing dex_operator dex_reviewer dex_admin; do
  head -c 32 /dev/urandom | base64 | tr -d '\n=+/' >"$d/$n"
done

# Throwaway Dex config for CI only (DEP-25 applies to real demos; this has no user accounts at all).
# Static test connector (mockCallback) plus one static client whose secret is random per run.
# The password DB is disabled, so there are no passwords or hashes to leak. Never committed.
# skipApprovalScreen: without it Dex stops every login on its "Grant Access" page, which no browserless or
# scripted client submits, so the callback is never reached and the session cookie is never issued.
client_secret=$(head -c 32 /dev/urandom | base64 | tr -d '\n=+/')
printf '%s' "$client_secret" >"$d/oidc_client_secret"
cat >"$d/dex_config.yaml" <<YAML
issuer: ${DEX_ISSUER:-http://localhost:8080/dex}
storage:
  type: memory
web:
  http: 0.0.0.0:5556
enablePasswordDB: false
oauth2:
  skipApprovalScreen: true
connectors:
  - type: mockCallback
    id: ci-mock
    name: CI test connector
staticClients:
  - id: relayforge-ci
    name: RelayForge CI
    secret: ${client_secret}
    redirectURIs:
      - "${callback}"
YAML
# Containers run as non-root users (backend UID 10001, Dex, Gateway) and read these bind-mounted files, so the
# files must be world-readable. The 0700 directory still keeps other host users out.
chmod 0644 "$d"/*
echo "created $(ls "$d" | wc -l) throwaway secret files"
