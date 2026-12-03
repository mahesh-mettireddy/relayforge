#!/usr/bin/env bash
# Health checks and a real login of the demo operator: GET /auth/login, the Dex password form, the callback,
# then GET /v1/me with the session cookie (scripts/ci/check_ci_identity.py). The password is read from
# .demo/demo-users.txt and passed through the environment of that one process; it is never printed.
# Exit codes: 0 healthy and logged in with a membership, non-zero otherwise.
set -euo pipefail
# shellcheck source=scripts/demo/lib.sh
. "$(dirname "${BASH_SOURCE[0]}")/lib.sh"
cd "$ROOT"
load_settings
validate_settings
[ -s "$USERS_FILE" ] || die "no demo users yet; run scripts/demo/up.sh first"
probe="http://$DEMO_BIND:8080"
[ "$DEMO_BIND" = "0.0.0.0" ] && probe="http://127.0.0.1:8080"
for path in /healthz /health/live /health/ready; do
  curl -fsS -o /dev/null "$probe$path" || die "health check $path failed"
  note "health $path ok"
done
# The login must use the public URL: Dex redirects to the issuer and the callback registered for this install.
E2E_USER="$(user_field operator 2)" E2E_PASSWORD="$(user_field operator 4)" \
  python3 "$ROOT/scripts/ci/check_ci_identity.py" --base-url "$DEMO_PUBLIC_URL"
