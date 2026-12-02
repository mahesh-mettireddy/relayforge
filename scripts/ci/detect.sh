#!/usr/bin/env bash
# Reports which components exist so stage jobs run only when their inputs exist.
# A skipped stage is NOT_STARTED, never PASSED. ci-release.yml fails if any stage was skipped.
set -euo pipefail
out="${GITHUB_OUTPUT:-/dev/stdout}"
chk() { if [ -e "$2" ]; then echo "$1=true" >>"$out"; else echo "$1=false" >>"$out"; fi; }
chk has_backend backend/pyproject.toml
chk has_frontend frontend/package.json
chk has_gateway reasoning-worker/package.json
chk has_compose deploy/compose/compose.yml
# has_integration is only the compose stack tests. retention, context-engine and api tests run against a scratch
# PostgreSQL in their own ci-integration jobs, so they do not count here.
chk has_integration tests/integration/stack
chk has_security tests/security
chk has_e2e frontend/playwright.config.ts
chk has_chaos tests/chaos
chk has_evals evals/datasets
