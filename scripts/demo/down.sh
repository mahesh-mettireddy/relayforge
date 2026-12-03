#!/usr/bin/env bash
# Stop the RelayForge demo. Containers and networks are removed; the volumes (PostgreSQL, example data), the
# secrets and the users under .demo/ are kept, so scripts/demo/up.sh resumes the same install.
set -euo pipefail
# shellcheck source=scripts/demo/lib.sh
. "$(dirname "${BASH_SOURCE[0]}")/lib.sh"
cd "$ROOT"
command -v docker >/dev/null 2>&1 || die "'docker' is required on the host"
load_settings
validate_settings
export_compose_env
docker compose down --remove-orphans
note "stopped; data kept. Start again with scripts/demo/up.sh, delete everything with scripts/demo/reset.sh --yes"
