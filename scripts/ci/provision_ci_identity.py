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


def user_id(env: Mapping[str, str], key: str = "E2E_DEX_USER_ID") -> str:
    raw = env.get(key, "")
    try:
        parsed = uuid.UUID(raw)
    except ValueError:
        raise SystemExit(f"{key} is missing or not a UUID (make_dex_identity.py not run?)") from None
    if str(parsed) != raw:
        raise SystemExit(f"{key} must be the canonical hyphenated UUID")
    return str(parsed)


def build_command(
    env: Mapping[str, str], *, workspace: str = WORKSPACE, foreign: bool = False, connector_author: bool = False,
) -> list[str]:
    issuer = env.get("DEX_ISSUER") or DEFAULT_ISSUER
    dex_id = user_id(env)
    email, role = EMAIL, ROLE
    if connector_author:
        if foreign or workspace != WORKSPACE or issuer != DEFAULT_ISSUER:
            raise SystemExit("connector author requires the primary CI workspace and exact synthetic issuer")
        author_id = user_id(env, "E2E_AUTHOR_DEX_USER_ID")
        if author_id == dex_id:
            raise SystemExit("connector author must be a separate identity")
        dex_id, email, role = author_id, "ci-author@example.test", "integration_engineer"
    if foreign:
        # Give the foreign workspace a distinct principal without issuing login credentials.
        dex_id = str(uuid.uuid5(uuid.UUID(dex_id), "foreign-workspace"))
        email = "ci-foreign@example.test"
    return [
        "docker", "compose", "run", "--rm", "--no-deps",
        "-e", "RELAYFORGE_PROVISIONING_PROFILE=ci",
        "-e", f"RELAYFORGE_PROVISIONING_ISSUERS={issuer}",
        "-e", "RELAYFORGE_ENV=ci",
        "--entrypoint", "/bin/sh",
        "migrate",
        "-ec", WRAPPER, "provisioning",
        "ensure-member", "--profile", "ci", "--issuer", issuer,
        "--dex-user-id", dex_id, "--email", email,
        "--workspace", workspace, "--role", role,
    ]


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--workspace-isolation", action="store_true")
    parser.add_argument("--with-connector-author", action="store_true")
    parser.add_argument("--register-sql-revision", type=uuid.UUID)
    args = parser.parse_args()
    env = os.environ
    if args.register_sql_revision:
        command = build_command(env, connector_author=True)
        index = command.index("ensure-member")
        command[index] = "register-ci-sql-read"
        role_index = command.index("--role")
        command[role_index:] = ["--revision-id", str(args.register_sql_revision)]
        return subprocess.run(command, check=False).returncode  # noqa: S603 (fixed command)
    if args.with_connector_author and not args.workspace_isolation:
        parser.error("--with-connector-author requires --workspace-isolation")
    author_command = build_command(env, connector_author=True) if args.with_connector_author else None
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
    if author_command:
        return subprocess.run(author_command, check=False).returncode  # noqa: S603 (fixed command)
    return 0


if __name__ == "__main__":
    sys.exit(main())
