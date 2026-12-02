#!/usr/bin/env bash
# Creates the secret files the example services need, next to the platform secrets (same SECRETS_DIR).
# Values are random, written with mode 0600 and never printed. Existing files are kept, so re-running is safe.
# Usage: bash examples/scripts/make_example_secrets.sh [secrets-dir]      (default: .ci-secrets)
# Containers run as non-root uids and must read the files: on a throwaway host run `chmod -R a+rX <dir>`.
set -euo pipefail
umask 077
d="${1:-.ci-secrets}"
mkdir -p "$d"
for n in example_pg_admin example_pg_reader example_tickets_read_token example_tickets_write_token example_mcp_token; do
  [ -s "$d/$n" ] || head -c 32 /dev/urandom | base64 | tr -d '\n=+/' >"$d/$n"
done
echo "example secrets present in $d: $(ls "$d" | grep -c '^example_')"
