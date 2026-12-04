#!/usr/bin/env bash
# Shared settings and helpers of scripts/demo/*.sh. Sourced, never executed.
# The demo uses the existing Compose files unchanged in structure: deploy/compose/compose.yml with the profiles
# app and demo, plus examples/compose.demo.yml for the synthetic legacy systems.

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
DEMO_DIR="$ROOT/.demo"                      # gitignored: secrets, generated users, runtime settings
SECRETS_DIR="$DEMO_DIR/secrets"
USERS_FILE="$DEMO_DIR/demo-users.txt"       # mode 0600, the only file that holds the demo passwords
TENANT_FILE="$DEMO_DIR/tenant_id"          # the demo workspace id, for the activation sweep of the worker
RUNTIME_ENV="$DEMO_DIR/runtime.env"         # non-secret Compose settings, for operators and CI
SETTINGS_FILE="$ROOT/deploy/demo/.env"
# shellcheck disable=SC2034  # used by the scripts that source this file
DEMO_ROLES=(operator reviewer engineer publisher evaluator activator auditor)

die() { echo "demo: $*" >&2; exit 1; }
note() { echo "demo: $*"; }

# Plain KEY=VALUE parsing of deploy/demo/.env (or the template). Unknown keys and anything else are rejected.
load_settings() {
  DEMO_BIND=127.0.0.1
  DEMO_PUBLIC_URL=http://localhost:8080
  DEMO_WORKSPACE=demo-reconciliation
  DEMO_EMAIL_DOMAIN=example.test
  DEMO_WAIT_TIMEOUT=900
  # Capacity profile of the demo. Production keeps the application defaults (deploy/compose/compose.yml).
  DEMO_MAX_CONCURRENT_RUNS=1
  DEMO_WORKER_MAX_CONCURRENT_ACTIVITIES=2
  DEMO_WORKER_MAX_CONCURRENT_WORKFLOW_TASKS=2
  DEMO_API_POOL_MIN=1
  DEMO_API_POOL_MAX=4
  DEMO_API_POOL_TIMEOUT_SECONDS=5
  DEMO_SSE_MAX_STREAMS_PER_PRINCIPAL=2
  DEMO_SSE_MAX_STREAMS_PER_TENANT=10
  local file="$SETTINGS_FILE" line key value
  [ -f "$file" ] || return 0
  while IFS= read -r line || [ -n "$line" ]; do
    line="${line%$'\r'}"
    case "$line" in ''|'#'*) continue ;; esac
    key="${line%%=*}"
    value="${line#*=}"
    case "$key" in
      DEMO_BIND|DEMO_PUBLIC_URL|DEMO_WORKSPACE|DEMO_EMAIL_DOMAIN|DEMO_WAIT_TIMEOUT|DEMO_MAX_CONCURRENT_RUNS|DEMO_WORKER_MAX_CONCURRENT_ACTIVITIES|DEMO_WORKER_MAX_CONCURRENT_WORKFLOW_TASKS|DEMO_API_POOL_MIN|DEMO_API_POOL_MAX|DEMO_API_POOL_TIMEOUT_SECONDS|DEMO_SSE_MAX_STREAMS_PER_PRINCIPAL|DEMO_SSE_MAX_STREAMS_PER_TENANT) printf -v "$key" '%s' "$value" ;;
      *) die "unknown setting '$key' in deploy/demo/.env" ;;
    esac
  done <"$file"
}

validate_settings() {
  [[ "$DEMO_BIND" =~ ^([0-9]{1,3}\.){3}[0-9]{1,3}$ ]] || die "DEMO_BIND must be an IPv4 address, for example 127.0.0.1"
  [[ "$DEMO_WORKSPACE" =~ ^[a-z0-9-]{3,63}$ ]] || die "DEMO_WORKSPACE must match ^[a-z0-9-]{3,63}$"
  [[ "$DEMO_EMAIL_DOMAIN" =~ ^[a-z0-9.-]+\.[a-z]{2,}$ ]] || die "DEMO_EMAIL_DOMAIN is not a domain name"
  [[ "$DEMO_WAIT_TIMEOUT" =~ ^[0-9]+$ ]] || die "DEMO_WAIT_TIMEOUT must be a number of seconds"
  local capacity
  for capacity in DEMO_MAX_CONCURRENT_RUNS DEMO_WORKER_MAX_CONCURRENT_ACTIVITIES DEMO_WORKER_MAX_CONCURRENT_WORKFLOW_TASKS DEMO_API_POOL_MIN DEMO_API_POOL_MAX DEMO_API_POOL_TIMEOUT_SECONDS \
                  DEMO_SSE_MAX_STREAMS_PER_PRINCIPAL DEMO_SSE_MAX_STREAMS_PER_TENANT; do
    [[ "${!capacity}" =~ ^[1-9][0-9]{0,3}$ ]] || die "$capacity must be a positive whole number (at most 9999)"
  done
  [ "$DEMO_API_POOL_MAX" -ge "$DEMO_API_POOL_MIN" ] || die "DEMO_API_POOL_MAX must not be below DEMO_API_POOL_MIN"
  DEMO_PUBLIC_URL="${DEMO_PUBLIC_URL%/}"
  case "$DEMO_PUBLIC_URL" in
    http://localhost:8080|http://127.0.0.1:8080) ;;
    https://*) [[ "$DEMO_PUBLIC_URL" =~ ^https://[A-Za-z0-9.-]+(:[0-9]+)?$ ]] || die "DEMO_PUBLIC_URL must be scheme://host[:port]" ;;
    *) die "DEMO_PUBLIC_URL must be http://localhost:8080, http://127.0.0.1:8080 or an https URL (cookies are Secure)" ;;
  esac
}

# Everything Compose needs comes from these variables, so down.sh, reset.sh, check.sh and CI address the same
# project. None of them is a secret: SECRETS_DIR is a path.
export_compose_env() {
  export COMPOSE_FILE="$ROOT/deploy/compose/compose.yml:$ROOT/examples/compose.demo.yml"
  export COMPOSE_PROFILES=app,demo
  export SECRETS_DIR
  export RELAYFORGE_RELEASE_PROFILE=l1-shadow
  export RELAYFORGE_DEMO_EXPORTS="$DEMO_DIR/exports"
  export CADDY_BIND="$DEMO_BIND"
  export DEX_ISSUER="$DEMO_PUBLIC_URL/dex"
  export RF_OIDC_REDIRECT_URI="$DEMO_PUBLIC_URL/auth/callback"
  export RF_ALLOWED_ORIGINS="$DEMO_PUBLIC_URL"
  export EXAMPLE_RESTART=unless-stopped
  # Capacity profile: small pools and bounded streams. The run limit is applied by provisioning.
  export RELAYFORGE_DEMO_MAX_CONCURRENT_RUNS="$DEMO_MAX_CONCURRENT_RUNS"
  export RELAYFORGE_WORKER_MAX_CONCURRENT_ACTIVITIES="$DEMO_WORKER_MAX_CONCURRENT_ACTIVITIES"
  export RELAYFORGE_WORKER_MAX_CONCURRENT_WORKFLOW_TASKS="$DEMO_WORKER_MAX_CONCURRENT_WORKFLOW_TASKS"
  export RF_API_POOL_MIN="$DEMO_API_POOL_MIN" RF_API_POOL_MAX="$DEMO_API_POOL_MAX"
  export RF_API_POOL_TIMEOUT_SECONDS="$DEMO_API_POOL_TIMEOUT_SECONDS"
  export RF_SSE_MAX_STREAMS_PER_PRINCIPAL="$DEMO_SSE_MAX_STREAMS_PER_PRINCIPAL"
  export RF_SSE_MAX_STREAMS_PER_TENANT="$DEMO_SSE_MAX_STREAMS_PER_TENANT"
  # The worker's activation sweep cannot list tenants, so it is told the demo workspace. Empty until up.sh has
  # provisioned the workspace once; up.sh then recreates the worker with the id.
  RELAYFORGE_ACTIVATION_SWEEP_TENANTS=""
  if [ -s "$TENANT_FILE" ]; then
    RELAYFORGE_ACTIVATION_SWEEP_TENANTS="$(head -n 1 "$TENANT_FILE")"
    [[ "$RELAYFORGE_ACTIVATION_SWEEP_TENANTS" =~ ^[0-9a-f-]{36}$ ]] || RELAYFORGE_ACTIVATION_SWEEP_TENANTS=""
  fi
  export RELAYFORGE_ACTIVATION_SWEEP_TENANTS
}

write_runtime_env() {
  umask 077
  {
    echo "# Generated by scripts/demo/up.sh. Non-secret Compose settings of this install."
    for k in COMPOSE_FILE COMPOSE_PROFILES SECRETS_DIR RELAYFORGE_DEMO_EXPORTS RELAYFORGE_RELEASE_PROFILE CADDY_BIND DEX_ISSUER RF_OIDC_REDIRECT_URI RF_ALLOWED_ORIGINS \
             EXAMPLE_RESTART RELAYFORGE_ACTIVATION_SWEEP_TENANTS DEMO_PUBLIC_URL DEMO_WORKSPACE \
             RELAYFORGE_DEMO_MAX_CONCURRENT_RUNS RELAYFORGE_WORKER_MAX_CONCURRENT_ACTIVITIES \
             RELAYFORGE_WORKER_MAX_CONCURRENT_WORKFLOW_TASKS RF_API_POOL_MIN RF_API_POOL_MAX RF_API_POOL_TIMEOUT_SECONDS \
             RF_SSE_MAX_STREAMS_PER_PRINCIPAL RF_SSE_MAX_STREAMS_PER_TENANT; do
      printf '%s=%s\n' "$k" "${!k}"
    done
  } >"$RUNTIME_ENV"
}

require_tools() {
  local t
  for t in docker python3 curl; do command -v "$t" >/dev/null 2>&1 || die "'$t' is required on the host"; done
  docker compose version >/dev/null 2>&1 || die "the Docker Compose v2 plugin ('docker compose') is required"
  docker info >/dev/null 2>&1 || die "the Docker daemon is not reachable by this user"
}

# Field N (1-based) of the line for ROLE in the users file: role email userID password.
user_field() {
  awk -v role="$1" -v n="$2" '$1 == role { print $n }' "$USERS_FILE"
}
