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
# The compose stack job needs tests that run against the stack. tests/integration/retention runs against a scratch
# PostgreSQL in its own job (ci-integration `retention`), and tests/integration/api in its own job (`api`), so neither
# counts here.
if find tests/integration -name 'test_*.py' -not -path 'tests/integration/retention/*' -not -path 'tests/integration/api/*' 2>/dev/null | grep -q .; then
  echo "has_integration=true" >>"$out"
else
  echo "has_integration=false" >>"$out"
fi
chk has_security tests/security
chk has_e2e frontend/playwright.config.ts
chk has_chaos tests/chaos
chk has_evals evals/datasets
