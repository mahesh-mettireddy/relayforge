#!/usr/bin/env bash
# One-command RelayForge demo on a Linux Docker host. Synthetic data only. Safe to run again: existing secrets,
# users and volumes are kept, so a second run restarts the same install.
#
#   scripts/demo/up.sh        start or resume the demo
#   scripts/demo/check.sh     health checks and a real login as the operator
#   scripts/demo/down.sh      stop it, keep the data
#   scripts/demo/reset.sh --yes   delete the demo data and secrets
#
# Steps: generate per-install secrets and Dex users under .demo/ (gitignored), build and start the Compose stack
# (profiles app and demo, plus examples/compose.demo.yml), run the database migrations, check that only Caddy
# publishes a port, wait for the health checks, provision the demo workspace through the supported entry point
# (python -m relayforge.entrypoints.provisioning ensure-demo-workspace), then print the URL and the users.
# Passwords are written only to .demo/demo-users.txt (mode 0600), never to the terminal.
#
# Exit codes: 0 ready, 1 failure, 3 the stack runs but a provisioning step reported NOT_AVAILABLE.
set -euo pipefail
# shellcheck source=scripts/demo/lib.sh
. "$(dirname "${BASH_SOURCE[0]}")/lib.sh"
cd "$ROOT"

require_tools
load_settings
validate_settings
export_compose_env
umask 077
mkdir -p "$DEMO_DIR" "$SECRETS_DIR"
chmod 0700 "$DEMO_DIR" "$SECRETS_DIR"
write_runtime_env

random() { head -c 32 /dev/urandom | base64 | tr -d '\n=+/'; }

# ---- 1. secrets: random per install, created once, never printed ------------------------------------------------
for name in pg_admin pg_api pg_worker pg_relay pg_grader pg_backup pg_temporal pg_temporal_schema backup_key \
            gateway_hs256 session_signing oidc_client_secret; do
  [ -s "$SECRETS_DIR/$name" ] || random >"$SECRETS_DIR/$name"
done
bash "$ROOT/examples/scripts/make_example_secrets.sh" "$SECRETS_DIR" >/dev/null
# Containers run as non-root uids (backend 10001, Dex, the gateway, PostgreSQL) and read these files through
# bind mounts. The files are readable, the directory stays 0700 so other host users cannot reach them.
chmod 0644 "$SECRETS_DIR"/*

# ---- 2. one Dex user per demo role, distinct identities (SEC-27) ------------------------------------------------
# A users file from an older install may lack a role: append only the missing
# roles, keep the existing users and passwords, and rebuild the Dex configuration.
touch "$USERS_FILE"
chmod 0600 "$USERS_FILE"
for role in "${DEMO_ROLES[@]}"; do
  if [ -z "$(user_field "$role" 1)" ]; then
    printf '%s %s %s %s\n' "$role" "demo-$role@$DEMO_EMAIL_DOMAIN" "$(cat /proc/sys/kernel/random/uuid)" \
      "$(head -c 18 /dev/urandom | base64 | tr '+/' '-_')" >>"$USERS_FILE"
    rm -f "$SECRETS_DIR/dex_config.yaml"  # new users need a new Dex config
  fi
done
chmod 0600 "$USERS_FILE"

# ---- 3. Dex configuration: password database with bcrypt hashes, the issuer and callback of this install --------
if [ ! -s "$SECRETS_DIR/dex_config.yaml" ]; then
  note "building the Caddy image (also used to compute the bcrypt hashes of the Dex users)"
  docker compose build --quiet caddy
  {
    cat <<YAML
issuer: $DEX_ISSUER
storage:
  type: memory
web:
  http: 0.0.0.0:5556
enablePasswordDB: true
oauth2:
  skipApprovalScreen: true
staticClients:
  - id: relayforge-ci
    name: RelayForge demo
    secret: $(cat "$SECRETS_DIR/oidc_client_secret")
    redirectURIs:
      - "$RF_OIDC_REDIRECT_URI"
staticPasswords:
YAML
    while read -r role email user_id password; do
      # The password goes to caddy on stdin, never into an argument list.
      hash="$(printf '%s\n' "$password" | docker compose run --rm --no-deps -T --entrypoint caddy caddy \
        hash-password --algorithm bcrypt --bcrypt-cost 10)"
      case "$hash" in \$2*) ;; *) die "could not compute a bcrypt hash for the $role user" ;; esac
      printf '  - email: %s\n    hash: "%s"\n    username: demo-%s\n    userID: %s\n' "$email" "$hash" "$role" "$user_id"
    done <"$USERS_FILE"
  } >"$SECRETS_DIR/dex_config.yaml.tmp"
  chmod 0644 "$SECRETS_DIR/dex_config.yaml.tmp"
  mv "$SECRETS_DIR/dex_config.yaml.tmp" "$SECRETS_DIR/dex_config.yaml"
fi

# The independent baseline and its inputs live under the install directory so reset owns their lifecycle.
source_exports="$ROOT/examples/financial-reconciliation/data"
install -d -m 0755 "$RELAYFORGE_DEMO_EXPORTS"
for export_file in ledger_2026-12-01.csv settlement_2026-12-01.csv settlement_2026-12-01.psv reference_rates.csv; do
  install -m 0644 "$source_exports/$export_file" "$RELAYFORGE_DEMO_EXPORTS/$export_file"
done

# ---- 4. build and start; the migrate one-shot runs before the API starts ---------------------------------------
note "building and starting the stack (first run builds every image; this takes several minutes)"
python3 "$ROOT/scripts/ci/compose_up.py" --wait-timeout "$DEMO_WAIT_TIMEOUT" --require \
  postgres temporal-schema temporal temporal-namespace migrate api relay worker gateway egress-proxy dex caddy \
  frontend example-postgres example-tickets example-mcp
python3 "$ROOT/scripts/ci/verify_stack.py" \
  --running postgres temporal api relay worker gateway egress-proxy dex caddy frontend example-postgres \
            example-tickets example-mcp \
  --oneshot temporal-schema temporal-namespace migrate

# ---- 5. exposure: Caddy is the only published port, on DEMO_BIND --------------------------------------------------
docker compose ps --format json | python3 "$ROOT/scripts/demo/demo_checks.py" ports "$DEMO_BIND"

# ---- 6. health ----------------------------------------------------------------------------------------------------
probe="http://$DEMO_BIND:8080"
[ "$DEMO_BIND" = "0.0.0.0" ] && probe="http://127.0.0.1:8080"
for path in /healthz /health/ready /dex/.well-known/openid-configuration; do
  ok=""
  for _ in $(seq 1 60); do
    if curl -fsS -o /dev/null "$probe$path"; then ok=1; break; fi
    sleep 2
  done
  [ -n "$ok" ] || die "health check $path did not pass"
done
curl -fsS "$probe/dex/.well-known/openid-configuration" | python3 "$ROOT/scripts/demo/demo_checks.py" issuer "$DEX_ISSUER"

# ---- 7. provisioning through the supported entry point -----------------------------------------------------------
run_provisioning() {
  # The owner's frozen evaluation dataset and declared thresholds are mounted read-only for the evaluation run.
  docker compose run --rm --no-deps -T \
    -e RELAYFORGE_PROVISIONING_PROFILE=demo -e "RELAYFORGE_PROVISIONING_ISSUERS=$DEX_ISSUER" -e RELAYFORGE_ENV=demo \
    -v "$ROOT/evals/financial-reconciliation:/srv/demo/evals:ro" \
    -e RELAYFORGE_RELEASE_PROFILE -e RELAYFORGE_DEMO_MAX_CONCURRENT_RUNS \
    -e RELAYFORGE_EVAL_DATASET_DIR=/srv/demo/evals -e RELAYFORGE_EVAL_THRESHOLDS_FILE=/srv/demo/evals/thresholds.v2.json \
    --entrypoint /bin/sh migrate -ec \
    'export RELAYFORGE_MIGRATE_DSN="host=postgres port=5432 dbname=relayforge user=rf_admin password=$(cat /run/secrets/pg_admin)"
     export RELAYFORGE_API_DSN="host=postgres port=5432 dbname=relayforge user=rf_api password=$(cat /run/secrets/pg_api)"
     exec python -m relayforge.entrypoints.provisioning "$@"' provisioning "$@"
}
help_text="$(run_provisioning ensure-demo-workspace --help)"
args=(ensure-demo-workspace --profile demo --issuer "$DEX_ISSUER" --workspace "$DEMO_WORKSPACE")
missing_roles=()
for role in "${DEMO_ROLES[@]}"; do
  [ "$role" = auditor ] && continue
  if grep -q -- "--$role-dex-user-id" <<<"$help_text"; then
    args+=("--$role-dex-user-id" "$(user_field "$role" 3)" "--$role-email" "$(user_field "$role" 2)")
  else
    missing_roles+=("$role")
  fi
done
shadow=""
if grep -q -- "--start-shadow-run" <<<"$help_text"; then
  shadow=1
fi

# The worker's activation sweep needs the tenant id (rf_worker cannot list tenants), and the id exists only after
# the workspace does. So on a fresh install the workspace is provisioned first WITHOUT admitting the shadow run, the
# worker is recreated with the id, and only then is the shadow run admitted. Recreating the worker after admission
# restarts it while the run is in flight. When the id is already known (a second run of up.sh) nothing is recreated.
summarize() {
  printf '%s\n' "$1" >"$DEMO_DIR/provisioning.json"
  python3 "$ROOT/scripts/demo/demo_checks.py" provisioning "$DEMO_DIR/provisioning.json" \
    ${missing_roles[@]+"${missing_roles[@]}"}
}
if [ -n "$shadow" ] && [ -z "${RELAYFORGE_ACTIVATION_SWEEP_TENANTS:-}" ]; then
  note "provisioning workspace $DEMO_WORKSPACE (without the shadow run until the worker knows the workspace)"
  result="$(run_provisioning "${args[@]}")" || die "provisioning was refused or failed (see the JSON on stderr above)"
  summary="$(summarize "$result")"
  tenant="$(sed -n 's/^workspace_id=//p' <<<"$summary" | head -n 1)"
  if [[ "$tenant" =~ ^[0-9a-f-]{36}$ ]]; then
    printf '%s\n' "$tenant" >"$TENANT_FILE"
    export RELAYFORGE_ACTIVATION_SWEEP_TENANTS="$tenant"
    write_runtime_env
    note "recreating the worker with the demo workspace for the activation sweep"
    docker compose up -d --no-deps --wait --wait-timeout "$DEMO_WAIT_TIMEOUT" worker
  fi
fi
if [ -n "$shadow" ]; then
  # The customer's existing baseline process (an independent program, not RelayForge) writes the baseline output
  # that the shadow run compares against, exactly as the CI seed does (scripts/ci/provision_ci_identity.py).
  data="$RELAYFORGE_DEMO_EXPORTS"
  python3 "$ROOT/examples/financial-reconciliation/baseline/baseline.py" \
    --settlement "$data/settlement_2026-12-01.csv" --ledger "$data/ledger_2026-12-01.csv" \
    --output "$data/baseline_result.json" >/dev/null
  args+=(--start-shadow-run)
fi
note "provisioning workspace $DEMO_WORKSPACE"
result="$(run_provisioning "${args[@]}")" || die "provisioning was refused or failed (see the JSON on stderr above)"
run_provisioning ensure-member --profile demo --issuer "$DEX_ISSUER" --workspace "$DEMO_WORKSPACE" \
  --role auditor --dex-user-id "$(user_field auditor 3)" --email "$(user_field auditor 2)" >/dev/null
status=0
summary="$(summarize "$result")"
grep -q '^NOT_AVAILABLE ' <<<"$summary" && status=3

# Without shadow-run support the worker is still given the tenant id, once.
tenant="$(sed -n 's/^workspace_id=//p' <<<"$summary" | head -n 1)"
if [[ "$tenant" =~ ^[0-9a-f-]{36}$ ]] && [ "$tenant" != "${RELAYFORGE_ACTIVATION_SWEEP_TENANTS:-}" ]; then
  printf '%s\n' "$tenant" >"$TENANT_FILE"
  export RELAYFORGE_ACTIVATION_SWEEP_TENANTS="$tenant"
  write_runtime_env
  note "recreating the worker with the demo workspace for the activation sweep"
  docker compose up -d --no-deps --wait --wait-timeout "$DEMO_WAIT_TIMEOUT" worker
fi

# ---- 7b. the shadow run started by provisioning, when this build supports it -------------------------------------
shadow_lines=""
if [ -n "$shadow" ]; then
  note "waiting for the demo shadow run (up to 300 seconds)"
  shadow_rc=0
  shadow_lines="$(E2E_USER="$(user_field operator 2)" E2E_PASSWORD="$(user_field operator 4)" \
    python3 "$ROOT/scripts/demo/wait_shadow_run.py" --provisioning "$DEMO_DIR/provisioning.json" \
      --base-url "$DEMO_PUBLIC_URL" --timeout 300 --result "$DEMO_DIR/shadow-run.json")" || shadow_rc=$?
  [ "$shadow_rc" -eq 0 ] || status=3
fi

# ---- 8. result ----------------------------------------------------------------------------------------------------
echo
echo "RelayForge demo: $DEMO_PUBLIC_URL  (published on $DEMO_BIND:8080 only)"
echo "Workspace: $DEMO_WORKSPACE (${summary%%$'\n'*})"
echo "Users (passwords in $USERS_FILE, mode 0600):"
while read -r role email _ _; do
  printf '  %-10s %s\n' "$role" "$email"
done <"$USERS_FILE"
if grep -q '^NOTE ' <<<"$summary"; then
  grep '^NOTE ' <<<"$summary" | sed 's/^NOTE /Note: /'
fi
if [ -n "$shadow_lines" ]; then
  echo "Shadow run:"
  while IFS= read -r line; do printf '  %s\n' "$line"; done <<<"$shadow_lines"
fi
if [ "$status" -ne 0 ]; then
  echo
  echo "The stack is running, but the demo workspace is not fully initialized:" >&2
  grep '^NOT_AVAILABLE ' <<<"$summary" | sed 's/^NOT_AVAILABLE /  - /' >&2
  if [ -n "$shadow" ] && [ "${shadow_rc:-0}" -ne 0 ]; then
    echo "  - the shadow run did not complete (see the status above)" >&2
  fi
  echo "These steps need the provisioning work that registers them through application services." >&2
fi
exit "$status"
