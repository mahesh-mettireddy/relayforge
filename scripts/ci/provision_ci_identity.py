"""Provision the CI identity through the backend's supported entry point (SEC-06, SEC-90).

Runs `python -m relayforge.entrypoints.provisioning ensure-member --profile ci` inside the `migrate` service
(image relayforge-api, secret pg_admin, network data) with `docker compose run --rm --no-deps`. The wrapper builds
RELAYFORGE_MIGRATE_DSN from /run/secrets/pg_admin inside the container exactly like the migrate service does, so no
password is in the argument list, the environment of this process or the Compose model. The entry point maps the
Dex userID to the token `sub` itself (dex_subject) and is idempotent. It prints only IDs. Exit code 0 is done and
2 is refused, both are passed through. check_ci_identity.py stays the fail-closed verifier that runs afterwards.
Input: E2E_DEX_USER_ID (written to GITHUB_ENV by make_dex_identity.py), optional DEX_ISSUER.
COMPOSE_FILE and COMPOSE_PROFILES come from the environment, as in the workflows.
"""
import os
import subprocess
import sys
import uuid
from collections.abc import Mapping

DEFAULT_ISSUER = "http://localhost:8080/dex"
EMAIL = "ci-user@example.test"
WORKSPACE = "ci-workspace"
ROLE = "operator"
WRAPPER = (
    'export RELAYFORGE_MIGRATE_DSN="host=postgres port=5432 dbname=relayforge user=rf_admin '
    'password=$(cat /run/secrets/pg_admin)"\n'
    'exec python -m relayforge.entrypoints.provisioning "$@"'
)


def user_id(env: Mapping[str, str]) -> str:
    raw = env.get("E2E_DEX_USER_ID", "")
    try:
        parsed = uuid.UUID(raw)
    except ValueError:
        raise SystemExit("E2E_DEX_USER_ID is missing or not a UUID (make_dex_identity.py not run?)") from None
    if str(parsed) != raw:
        raise SystemExit("E2E_DEX_USER_ID must be the canonical hyphenated UUID")
    return str(parsed)


def build_command(env: Mapping[str, str]) -> list[str]:
    issuer = env.get("DEX_ISSUER") or DEFAULT_ISSUER
    return [
        "docker", "compose", "run", "--rm", "--no-deps",
        "-e", "RELAYFORGE_PROVISIONING_PROFILE=ci",
        "-e", f"RELAYFORGE_PROVISIONING_ISSUERS={issuer}",
        "-e", "RELAYFORGE_ENV=ci",
        "--entrypoint", "/bin/sh",
        "migrate",
        "-ec", WRAPPER, "provisioning",
        "ensure-member", "--profile", "ci", "--issuer", issuer,
        "--dex-user-id", user_id(env), "--email", EMAIL,
        "--workspace", WORKSPACE, "--role", ROLE,
    ]


def main() -> int:
    cmd = build_command(os.environ)
    return subprocess.run(cmd, check=False).returncode


if __name__ == "__main__":
    sys.exit(main())
