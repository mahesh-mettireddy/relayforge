"""Composition root of the provisioning job for dev, CI and demo workspaces (SEC-06, SEC-90).

    python -m relayforge.entrypoints.provisioning ensure-member --profile ci --issuer ... --subject ... \
        --workspace ... --role operator
    python -m relayforge.entrypoints.provisioning ensure-demo-workspace --profile demo ...

Connects as rf_admin through RELAYFORGE_MIGRATE_DSN for identities. The demo steps connect as rf_api through
RELAYFORGE_API_DSN. Refuses unless RELAYFORGE_PROVISIONING_PROFILE equals `--profile`, RELAYFORGE_ENV is
one of dev, ci or demo (unset refuses) and the issuer is in RELAYFORGE_PROVISIONING_ISSUERS (comma
separated) or the
file named by RELAYFORGE_PROVISIONING_ISSUERS_FILE. Prints one JSON object with IDs and flags on stdout.
Exit codes: 0 done, 2 refused or invalid, 1 unexpected failure.
"""

import argparse
import json
import os
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path
from uuid import UUID

import psycopg

from relayforge.application.provisioning import guard
from relayforge.application.provisioning.dex import LOCAL_CONNECTOR_ID, dex_subject
from relayforge.application.provisioning.errors import ProvisioningRefused
from relayforge.application.provisioning.model import PROFILES, Identity
from relayforge.application.provisioning.roles import MAX_SCOPED_TTL_MINUTES, ROLE_GRANTS, SCOPED_ROLE_GRANTS
from relayforge.application.provisioning.service import DEFAULT_VALIDATION_WAIT_SECONDS, ProvisioningService
from relayforge.application.release_profile import ReleaseProfile
from relayforge.infrastructure.provisioning import EvalConfig, PgDemoSteps, PgProvisioningRepository


def _add_identity(parser: argparse.ArgumentParser, prefix: str, label: str, *, required: bool = True) -> None:
    flag = f"--{prefix}-" if prefix else "--"
    group = parser.add_mutually_exclusive_group(required=required)
    group.add_argument(f"{flag}subject", dest=f"{prefix or 'member'}_subject",
                       help=f"{label}: the ID token `sub` claim, used as given")
    group.add_argument(f"{flag}dex-user-id", dest=f"{prefix or 'member'}_dex_user_id",
                       help=f"{label}: the Dex static user's userID. `sub` is computed from it")
    parser.add_argument(f"{flag}email", dest=f"{prefix or 'member'}_email", default=None,
                        help=f"{label}: informational only, never matched")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="relayforge.entrypoints.provisioning", description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    def common(p: argparse.ArgumentParser) -> None:
        p.add_argument("--profile", required=True, choices=PROFILES)
        p.add_argument(
            "--issuer", required=True, help="exact OIDC issuer, for example http://localhost:8080/dex"
        )
        p.add_argument("--workspace", required=True, help="workspace slug, ^[a-z0-9-]{3,63}$")
        p.add_argument(
            "--dex-connector-id",
            default=LOCAL_CONNECTOR_ID,
            help="connector ID in the Dex subject (default: local, the password database)",
        )

    member = sub.add_parser("ensure-member", help="ensure workspace, principal, membership, grants")
    common(member)
    _add_identity(member, "", "member")
    member.add_argument("--role", required=True, choices=sorted(ROLE_GRANTS))
    member.add_argument("--workspace-name", default=None)

    scoped = sub.add_parser(
        "ensure-scoped-member",
        help="ensure a short-lived publisher, evaluator or activator bound to one named resource",
    )
    common(scoped)
    _add_identity(scoped, "", "member")
    scoped.add_argument("--role", required=True, choices=sorted(SCOPED_ROLE_GRANTS))
    scoped.add_argument(
        "--resource-id", required=True, type=UUID,
        help="publisher and activator: the contract ID. evaluator: the evaluation dataset ID",
    )
    scoped.add_argument(
        "--ttl-minutes", type=int, default=60, help=f"grant lifetime, 1 to {MAX_SCOPED_TTL_MINUTES}"
    )

    demo = sub.add_parser("ensure-demo-workspace", help="ensure the demo workspace, maker and checker")
    common(demo)
    _add_identity(demo, "operator", "operator (maker)")
    _add_identity(demo, "reviewer", "reviewer (checker)")
    _add_identity(
        demo, "engineer", "integration engineer (registers the connectors and drafts the contract)",
        required=False,
    )
    _add_identity(demo, "publisher", "contract publisher (scoped to the contract)", required=False)
    _add_identity(demo, "evaluator", "evaluator (scoped to an evaluation dataset)", required=False)
    _add_identity(demo, "activator", "activator (scoped to the contract, short-lived)", required=False)
    demo.add_argument(
        "--start-shadow-run", action="store_true",
        help="admit one real deterministic shadow run as the operator (needs the engineer and a publisher)",
    )
    demo.add_argument(
        "--prepare-gemini-shadow", action="store_true",
        help="prepare a separate advisory contract in disposable L1 CI without admitting a run",
    )
    demo.add_argument(
        "--validation-wait-seconds", type=float, default=DEFAULT_VALIDATION_WAIT_SECONDS,
        help="how long to wait for the worker to validate the connector revisions (default: %(default)s)",
    )
    register = sub.add_parser("register-ci-sql-read", help="bind the fixed synthetic READ capability")
    common(register)
    _add_identity(register, "", "existing CI connector author")
    register.add_argument("--revision-id", required=True, type=UUID)
    return parser


def _identity(args: argparse.Namespace, prefix: str) -> Identity:
    key = prefix or "member"
    subject = getattr(args, f"{key}_subject")
    if subject is None:
        subject = dex_subject(getattr(args, f"{key}_dex_user_id"), args.dex_connector_id)
    return Identity(args.issuer, subject, getattr(args, f"{key}_email"))


def _allowlist(environ: Mapping[str, str]) -> frozenset[str]:
    sources = [environ.get(guard.ISSUERS_ENV, "")]
    path = environ.get(guard.ISSUERS_FILE_ENV)
    if path:
        try:
            sources.append(Path(path).read_text(encoding="utf-8"))
        except OSError as exc:
            raise ProvisioningRefused("ISSUER_ALLOWLIST_BAD", "cannot read the allowlist file") from exc
    return guard.parse_allowlist(*sources)


def _eval_config(environ: Mapping[str, str]) -> EvalConfig | None:
    """The evaluation dataset directory and the owner's declared thresholds, when the deployment mounts them
    (RELAYFORGE_EVAL_DATASET_DIR, RELAYFORGE_EVAL_THRESHOLDS_FILE). Neither is guessed."""
    directory = (environ.get("RELAYFORGE_EVAL_DATASET_DIR") or "").strip()
    if not directory or not (environ.get("RELAYFORGE_EVAL_THRESHOLDS_FILE") or "").strip():
        return None
    from relayforge.entrypoints.api import eval_settings_from_env  # noqa: PLC0415 (heavy import, only when set)

    return EvalConfig(Path(directory), eval_settings_from_env(environ))


def run(argv: Sequence[str], environ: Mapping[str, str]) -> dict[str, object]:
    args = build_parser().parse_args(argv)
    try:
        release_profile = ReleaseProfile(environ.get("RELAYFORGE_RELEASE_PROFILE", ReleaseProfile.STANDARD))
    except ValueError:
        raise ProvisioningRefused("RELEASE_PROFILE_INVALID", "unsupported release profile") from None
    guard.require_profile(args.profile, environ)  # before any connection or file access
    if args.command == "ensure-demo-workspace" and args.prepare_gemini_shadow:
        guard.require_ci_fixture(args.profile, args.workspace, args.issuer, environ)
        if (
            release_profile is not ReleaseProfile.L1_SHADOW
            or args.start_shadow_run
            or args.evaluator_subject is not None
            or args.evaluator_dex_user_id is not None
            or args.activator_subject is not None
            or args.activator_dex_user_id is not None
        ):
            raise ProvisioningRefused(
                "GEMINI_PREPARATION_ONLY", "prepare this advisory contract in L1 CI without admitting a run",
            )
    dsn = environ.get("RELAYFORGE_MIGRATE_DSN")
    if not dsn:
        raise ProvisioningRefused("DSN_MISSING", "RELAYFORGE_MIGRATE_DSN is not set")
    repository = PgProvisioningRepository(lambda: psycopg.connect(dsn))
    allowed_issuers = _allowlist(environ)
    if args.command == "register-ci-sql-read":
        guard.require_ci_fixture(args.profile, args.workspace, args.issuer, environ)
        guard.require_issuer(args.issuer, allowed_issuers)
        capability = repository.register_ci_sql_read(_identity(args, ""), args.revision_id)
        return {"capability_id": str(capability), "connector_revision_id": str(args.revision_id)}
    service = ProvisioningService(
        repository,
        profile=args.profile,
        environ=environ,
        allowed_issuers=allowed_issuers,
    )
    if args.command == "ensure-member":
        result = service.ensure_member(
            workspace_slug=args.workspace,
            identity=_identity(args, ""),
            role_key=args.role,
            workspace_name=args.workspace_name,
        )
        return {"profile": args.profile, **result.to_json()}
    if args.command == "ensure-scoped-member":
        scoped_result = service.ensure_scoped_member(
            workspace_slug=args.workspace,
            identity=_identity(args, ""),
            role_key=args.role,
            resource_id=args.resource_id,
            ttl_minutes=args.ttl_minutes,
        )
        return {"profile": args.profile, **scoped_result.to_json()}

    def optional(prefix: str) -> Identity | None:
        given = (
            getattr(args, f"{prefix}_subject") is not None
            or getattr(args, f"{prefix}_dex_user_id") is not None
        )
        return _identity(args, prefix) if given else None

    engineer = optional("engineer")
    steps = None
    if engineer is not None:
        # The application stores run as rf_api, so membership, RLS, audit and revision checks execute as in
        # production (B2-07). rf_admin only writes the identities above.
        api_dsn = environ.get("RELAYFORGE_API_DSN")
        if not api_dsn:
            raise ProvisioningRefused("DSN_MISSING", "RELAYFORGE_API_DSN is not set")
        steps = PgDemoSteps(
            lambda: psycopg.connect(api_dsn),
            evaluation=_eval_config(environ),
            release_profile=release_profile,
            gemini_advisory=args.prepare_gemini_shadow,
        )
    return {
        "profile": args.profile,
        **service.ensure_demo_workspace(
            workspace_slug=args.workspace,
            operator=_identity(args, "operator"),
            reviewer=_identity(args, "reviewer"),
            engineer=engineer,
            publisher=optional("publisher"),
            evaluator=optional("evaluator"),
            activator=optional("activator"),
            steps=steps,
            start_shadow_run=args.start_shadow_run,
            validation_wait_seconds=args.validation_wait_seconds,
        ),
    }


def main(argv: Sequence[str] | None = None) -> int:
    try:
        out = run(sys.argv[1:] if argv is None else argv, os.environ)
    except ProvisioningRefused as refused:
        sys.stderr.write(json.dumps({"refused": refused.code, "message": refused.message}) + "\n")
        return 2
    sys.stdout.write(json.dumps(out, sort_keys=True) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
