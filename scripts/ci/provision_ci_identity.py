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
import argparse
import json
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


def build_command(env: Mapping[str, str], *, workspace: str = WORKSPACE, foreign: bool = False) -> list[str]:
    issuer = env.get("DEX_ISSUER") or DEFAULT_ISSUER
    dex_id = user_id(env)
    if foreign:
        # Give the foreign workspace a distinct principal without issuing login credentials.
        dex_id = str(uuid.uuid5(uuid.UUID(dex_id), "foreign-workspace"))
    return [
        "docker", "compose", "run", "--rm", "--no-deps",
        "-e", "RELAYFORGE_PROVISIONING_PROFILE=ci",
        "-e", f"RELAYFORGE_PROVISIONING_ISSUERS={issuer}",
        "-e", "RELAYFORGE_ENV=ci",
        "--entrypoint", "/bin/sh",
        "migrate",
        "-ec", WRAPPER, "provisioning",
        "ensure-member", "--profile", "ci", "--issuer", issuer,
        "--dex-user-id", dex_id, "--email", "ci-foreign@example.test" if foreign else EMAIL,
        "--workspace", workspace, "--role", ROLE,
    ]


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--workspace-isolation", action="store_true")
    args = parser.parse_args()
    env = os.environ
    if not args.workspace_isolation:
        return subprocess.run(build_command(env), check=False).returncode
    github_env = env.get("GITHUB_ENV")
    if not github_env:
        parser.error("--workspace-isolation requires GITHUB_ENV")
    for workspace in (WORKSPACE, "ci-workspace-secondary", "ci-workspace-foreign"):
        foreign = workspace == "ci-workspace-foreign"
        result = subprocess.run(  # noqa: S603  (fixed Docker command and validated UUID)
            build_command(env, workspace=workspace, foreign=foreign),
            check=False, capture_output=True, text=True,
        )
        if result.returncode:
            print(f"CI workspace provisioning failed for {workspace}", file=sys.stderr)
            return result.returncode
        workspace_id = uuid.UUID(json.loads(result.stdout)["workspace_id"])
        if foreign:
            with open(github_env, "a", encoding="utf-8") as destination:
                destination.write(f"E2E_FOREIGN_WORKSPACE_ID={workspace_id}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
