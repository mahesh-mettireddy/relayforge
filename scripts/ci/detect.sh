#!/usr/bin/env bash
# Reports which components exist so stage jobs run only when their inputs exist.
# A skipped stage is NOT_STARTED, never PASSED. ci-release.yml fails if any stage was skipped.
set -euo pipefail
out="${GITHUB_OUTPUT:-/dev/stdout}"
declare -A seen
chk() { if [ -e "$2" ]; then seen[$1]=true; else seen[$1]=false; fi; echo "$1=${seen[$1]}" >>"$out"; }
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
chk has_performance tests/performance
chk has_evals evals/datasets

# Dev optimisation (above) versus mandatory release verification (below). A job that is allowed to skip when its
# inputs are missing must never be the only thing standing between a missing suite and a green release. Set
# RF_REQUIRE to a space separated list of outputs (for example "has_compose has_integration") and this script
# exits 1 when any of them is not true, so a required suite cannot silently disappear.
missing=0
for name in ${RF_REQUIRE:-}; do
  if [ "${seen[$name]:-}" != "true" ]; then
    echo "::error::required suite input '$name' is ${seen[$name]:-unknown}; mandatory suites may not be skipped" >&2
    missing=1
  fi
done
exit "$missing"
