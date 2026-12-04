#!/usr/bin/env bash
# Delete the RelayForge demo: containers, networks, the Compose volumes of the demo (application database,
# Temporal data, example legacy database and ticket data) and the generated secrets and users under .demo/.
# Irreversible. Requires --yes. Run scripts/demo/up.sh afterwards for a clean install with new secrets.
set -euo pipefail
# shellcheck source=scripts/demo/lib.sh
. "$(dirname "${BASH_SOURCE[0]}")/lib.sh"
cd "$ROOT"
[ "${1:-}" = "--yes" ] || die "this deletes all demo data and secrets; run again with --yes to confirm"
command -v docker >/dev/null 2>&1 || die "'docker' is required on the host"
load_settings
validate_settings
export_compose_env
# The backup one-shot may have created a volume while its profile was explicitly active.
COMPOSE_PROFILES=app,demo,backup docker compose down --volumes --remove-orphans
# Only the generated directory inside this checkout is removed.
case "$DEMO_DIR" in "$ROOT/.demo") rm -rf -- "$DEMO_DIR" ;; *) die "unexpected demo directory $DEMO_DIR" ;; esac
note "demo data, secrets and users deleted. Run scripts/demo/up.sh for a new install"
