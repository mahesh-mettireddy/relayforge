#!/usr/bin/env bash
# Owner-operated, private L1 demo bootstrap on an OCI A1 ARM64 Ubuntu host.
set -euo pipefail

readonly REPOSITORY=https://github.com/mahesh-mettireddy/relayforge.git
readonly CANDIDATE=refs/heads/integration/relayforge-candidate
readonly PROJECT=relayforge-oci
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../../.." && pwd -P)"
cd "$ROOT"

die() { printf 'oci-bootstrap: %s\n' "$*" >&2; exit 1; }
usage() {
  printf 'Usage: bash scripts/deploy/oci/bootstrap.sh --sha <reviewed candidate SHA> [--check-only]\n'
}

if [ "${1:-}" = "--help" ]; then usage; exit 0; fi
if [[ "$#" -lt 2 || "$#" -gt 3 || "$1" != "--sha" ]]; then usage >&2; exit 2; fi
SHA="$2"
[[ "$SHA" =~ ^[0-9a-f]{40}$ ]] || die "a full lowercase reviewed SHA is required"
CHECK_ONLY="${3:-}"
[[ "$CHECK_ONLY" == "" || "$CHECK_ONLY" == "--check-only" ]] || die "unrecognized option"

[[ "$(id -u)" != 0 ]] || die "run as the dedicated non-root deployment account"
[[ "$(uname -m)" == aarch64 ]] || die "native ARM64 (aarch64) is required"
# shellcheck disable=SC1091
. /etc/os-release
[[ "${ID:-}" == ubuntu && "${VERSION_ID:-}" == 24.04 ]] || die "Ubuntu 24.04 LTS is required"
for command in git docker python3 curl flock; do
  command -v "$command" >/dev/null || die "$command is required"
done

# Ignore caller overrides (Compose project, image platform and remote Docker targets).
# These settings also apply to all child scripts and their Compose invocations.
readonly DOCKER_SOCKET=unix:///var/run/docker.sock
local_env() {
  env -i HOME="$HOME" PATH="$PATH" LC_ALL=C DOCKER_HOST="$DOCKER_SOCKET" COMPOSE_PROJECT_NAME="$PROJECT" "$@"
}
for path in .env deploy/compose/.env; do
  [[ ! -e "$path" && ! -L "$path" ]] || die "remove local Compose overrides from $path"
done
status="$(git --no-optional-locks status --porcelain)" || die "cannot inspect checkout status"
[[ -z "$status" ]] || die "the checkout must be clean"
[[ "$(git rev-parse HEAD)" == "$SHA" ]] || die "the checkout must be at the exact reviewed SHA"
remote="$(local_env git ls-remote --exit-code "$REPOSITORY" "$CANDIDATE")" ||
  die "could not verify the authoritative candidate ref"
[[ "$remote" == "$SHA"$'\t'"$CANDIDATE" ]] || die "the reviewed SHA is no longer the candidate head"

# shellcheck source=scripts/demo/lib.sh
. "$ROOT/scripts/demo/lib.sh"
load_settings
validate_settings
[[ "$DEMO_BIND" == "127.0.0.1" && "$DEMO_PUBLIC_URL" == "http://localhost:8080" ]] ||
  die "this bootstrap only permits the private loopback demo at http://localhost:8080"
export_compose_env
[[ "$(nproc)" -ge 2 ]] || die "at least two CPUs are required"
mem_kib="$(awk '$1 == "MemTotal:" { print $2 }' /proc/meminfo)"
[[ "$mem_kib" -ge 10485760 ]] || die "at least 10 GiB of visible memory is required (use the 12 GB A1 shape)"
[[ "$(local_env docker compose version --short)" =~ ^v?2\. ]] || die "Docker Compose v2 is required"
daemon="$(local_env docker info --format '{{.OSType}} {{.Architecture}} {{.DockerRootDir}}')" ||
  die "configure the deployment account to reach the local Docker daemon"
read -r docker_os docker_arch docker_root <<<"$daemon"
[[ "$docker_os" == linux && ( "$docker_arch" == aarch64 || "$docker_arch" == arm64 ) ]] ||
  die "the local Docker daemon must run natively on Linux ARM64"
for disk in "$ROOT" "$docker_root"; do
  free_kib="$(df -Pk -- "$disk" | awk 'END { print $4 }')" || die "cannot check the Docker or checkout filesystem"
  [[ "$free_kib" =~ ^[0-9]+$ && "$free_kib" -ge 26214400 ]] || die "at least 25 GiB free is required"
done

# Verify the resolved model before starting anything. The base demo still checks resulting host ports.
local_env env COMPOSE_FILE="$COMPOSE_FILE" COMPOSE_PROFILES="$COMPOSE_PROFILES" \
  CADDY_BIND="$CADDY_BIND" SECRETS_DIR="$SECRETS_DIR" DEX_ISSUER="$DEX_ISSUER" \
  RF_OIDC_REDIRECT_URI="$RF_OIDC_REDIRECT_URI" RF_ALLOWED_ORIGINS="$RF_ALLOWED_ORIGINS" \
  RELAYFORGE_RELEASE_PROFILE="$RELAYFORGE_RELEASE_PROFILE" \
  RELAYFORGE_DEMO_EXPORTS="$RELAYFORGE_DEMO_EXPORTS" EXAMPLE_RESTART="$EXAMPLE_RESTART" \
  RELAYFORGE_ACTIVATION_SWEEP_TENANTS="$RELAYFORGE_ACTIVATION_SWEEP_TENANTS" \
  docker compose config --format json |
  python3 "$ROOT/scripts/deploy/oci/check_compose.py"
printf 'OCI private L1 preflight passed for %s.\n' "$SHA"
[[ "$CHECK_ONLY" == "--check-only" ]] && exit 0

# Initial install or same-revision resume only. Never replace a running version or migrate an unreviewed release.
[[ ! -L "$DEMO_DIR" ]] || die "the generated demo directory must not be a symlink"
umask 077
exec 9>"$(git rev-parse --git-path relayforge-oci.lock)"
flock -n 9 || die "another OCI bootstrap is in progress"
approval="$DEMO_DIR/oci-approved-sha"
if [[ -e "$DEMO_DIR" ]]; then
  [[ -f "$approval" && ! -L "$approval" && "$(<"$approval")" == "$SHA" ]] ||
    die "existing state is not owned by this exact SHA; review backup and migration before updating"
else
  filter="label=com.docker.compose.project=$PROJECT"
  containers="$(local_env docker ps -aq --filter "$filter")" || die "cannot inspect existing containers"
  volumes="$(local_env docker volume ls -q --filter "$filter")" || die "cannot inspect existing volumes"
  networks="$(local_env docker network ls -q --filter "$filter")" || die "cannot inspect existing networks"
  [[ -z "$containers$volumes$networks" ]] ||
    die "this Docker host already has resources for $PROJECT; use the original install checkout"
  mkdir -m 0700 "$DEMO_DIR"
  printf '%s\n' "$SHA" >"$approval"
fi
local_env bash scripts/demo/up.sh
local_env bash scripts/demo/check.sh
printf 'OCI private L1 demo is ready on loopback (Compose project %s).\n' "$PROJECT"
