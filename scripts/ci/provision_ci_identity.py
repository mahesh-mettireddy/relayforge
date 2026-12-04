"""Provision the CI identity through the backend's supported entry point (SEC-06, SEC-90).

Runs `python -m relayforge.entrypoints.provisioning ensure-member --profile ci` inside the `migrate` service
(image relayforge-api, secret pg_admin, network data) with `docker compose run --rm --no-deps`. The wrapper builds
RELAYFORGE_MIGRATE_DSN from /run/secrets/pg_admin inside the container exactly like the migrate service does, so no
password is in the argument list, the environment of this process or the Compose model. The entry point maps the
Dex userID to the token `sub` itself (dex_subject) and is idempotent. It prints only IDs. Exit code 0 is done and
2 is refused, both are passed through. check_ci_identity.py stays the fail-closed verifier that runs afterwards.
Input: E2E_DEX_USER_ID (written to GITHUB_ENV by make_dex_identity.py), optional DEX_ISSUER.

`--seed-demo-workspace` runs the business workflow of the demo through `ensure-demo-workspace --start-shadow-run`
in the CI workspace (connectors, validation, capabilities, contract, publication, one real deterministic shadow
run), waits (bounded) for the run to reach a terminal state through the API and writes the real IDs to GITHUB_ENV
(E2E_SHADOW_RUN_ID, E2E_DEMO_CONTRACT_ID). It needs the stack of the demo profile with the worker mounts of
examples/compose.demo.yml (FILE root and the SQL reader). It never creates a run, approval or result by itself, and
it fails when a step is NOT_AVAILABLE or the run does not complete.
COMPOSE_FILE and COMPOSE_PROFILES come from the environment, as in the workflows.

The same seed also prepares the L1 browser fixtures (TASK-33, ADR-22 tiers) through the public API as the CI
operator and engineer, with CSRF, Origin and Idempotency-Key exactly like a browser: a disposable shadow run that is
paused and resumed (E2E_COMMAND_RUN_ID), a second disposable shadow run that is cancelled (E2E_CANCEL_RUN_ID), and the
api_011 body of a disposable connector (E2E_CONNECTOR_JSON), with E2E_ALLOW_MUTATION=1. Nothing is written to the
database directly and no run, command or approval is invented. L2 fixtures (approvals, live runs) are not seeded.
"""
import argparse
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request
import uuid
from collections.abc import Callable, Mapping
from pathlib import Path

DEFAULT_ISSUER = "http://localhost:8080/dex"
EMAIL = "ci-user@example.test"
WORKSPACE = "ci-workspace"
ROLE = "operator"
_ADMIN_DSN = (
    'test -r /run/secrets/pg_admin || { echo "provisioning: secret pg_admin is not mounted in this service" >&2; exit 1; }\n'
    'export RELAYFORGE_MIGRATE_DSN="host=postgres port=5432 dbname=relayforge user=rf_admin '
    'password=$(cat /run/secrets/pg_admin)"\n'
)
_API_DSN = (
    'test -r /run/secrets/pg_api || { echo "provisioning: secret pg_api is not mounted in this service '
    '(run with examples/compose.demo.yml)" >&2; exit 1; }\n'
    'export RELAYFORGE_API_DSN="host=postgres port=5432 dbname=relayforge user=rf_api '
    'password=$(cat /run/secrets/pg_api)"\n'
)
_EXEC = 'exec python -m relayforge.entrypoints.provisioning "$@"'
# Identity commands only need the admin DSN. The demo steps connect as rf_api (B2-07), so the demo seed needs the
# pg_api secret too, which only the demo overlay mounts in `migrate`. Both fail fast with an explicit message.
WRAPPER = _ADMIN_DSN + _EXEC
SEED_WRAPPER = _ADMIN_DSN + _API_DSN + _EXEC
# Compose files the seed runs against (relative to the repository root, where the workflows run it).
SEED_COMPOSE_FILES = ("deploy/compose/compose.yml", "examples/compose.demo.yml")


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
    env: Mapping[str, str],
    *,
    workspace: str = WORKSPACE,
    foreign: bool = False,
    connector_author: bool = False,
    auditor: bool = False,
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
    if auditor:
        if connector_author or foreign or workspace != WORKSPACE or issuer != DEFAULT_ISSUER:
            raise SystemExit("auditor requires the primary CI workspace and exact synthetic issuer")
        auditor_id = user_id(env, "E2E_AUDITOR_DEX_USER_ID")
        if auditor_id in {dex_id, env.get("E2E_AUTHOR_DEX_USER_ID")}:
            raise SystemExit("the auditor must be a separate identity")
        dex_id, email, role = auditor_id, "ci-auditor@example.test", "auditor"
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


PUBLISHER_EMAIL = "ci-publisher@example.test"
PUBLISHER_TTL_MINUTES = 240
DRAFT_FIELDS = (
    "input_schema", "output_schema", "business_assertions", "budgets", "default_mode", "approval_policy",
    "evaluation_requirements", "step_graph", "capability_ids", "prompt_version_id", "model_profile_id",
    "policy_version_id", "privacy_version_id",
)  # fmt: skip

ROOT = Path(__file__).resolve().parents[2]
EXAMPLE = ROOT / "examples" / "financial-reconciliation"
EVALS = ROOT / "evals" / "financial-reconciliation"
SEED_ROLES = ("reviewer", "publisher", "evaluator", "activator")
TERMINAL = frozenset({"COMPLETED", "FAILED", "DENIED", "CANCELLED", "EXPIRED", "NEEDS_RECONCILIATION"})


def seed_identities(env: Mapping[str, str]) -> dict[str, str]:
    """Dex user IDs of the demo roles. The operator and the engineer exist already (make_dex_identity.py). The
    others are principals without login credentials, derived from the operator's ID."""
    operator = user_id(env)
    engineer = user_id(env, "E2E_AUTHOR_DEX_USER_ID")
    if engineer == operator:
        raise SystemExit("the engineer must be a separate identity")
    ids = {"operator": operator, "engineer": engineer}
    for role in SEED_ROLES:
        ids[role] = str(uuid.uuid5(uuid.UUID(operator), f"ci-seed-{role}"))
    return ids


def build_seed_command(env: Mapping[str, str], *, wait_seconds: int = 300) -> list[str]:
    issuer = env.get("DEX_ISSUER") or DEFAULT_ISSUER
    ids = seed_identities(env)
    args = [
        "ensure-demo-workspace", "--profile", "ci", "--issuer", issuer, "--workspace", WORKSPACE,
        "--start-shadow-run", "--validation-wait-seconds", str(wait_seconds),
    ]
    for role, dex_id in ids.items():
        args += [f"--{role}-dex-user-id", dex_id, f"--{role}-email", f"ci-{role}@example.test"]
    return [
        "docker", "compose", *(x for f in SEED_COMPOSE_FILES for x in ("-f", f)),
        "run", "--rm", "--no-deps",
        "-e", "RELAYFORGE_PROVISIONING_PROFILE=ci",
        "-e", f"RELAYFORGE_PROVISIONING_ISSUERS={issuer}",
        "-e", "RELAYFORGE_ENV=ci",
        # The owner's frozen dataset and declared thresholds, read-only, for the persisted evaluation run.
        "-v", f"{EVALS}:/srv/demo/evals:ro",
        "-e", "RELAYFORGE_EVAL_DATASET_DIR=/srv/demo/evals",
        "-e", "RELAYFORGE_EVAL_THRESHOLDS_FILE=/srv/demo/evals/thresholds.v2.json",
        "--entrypoint", "/bin/sh",
        "migrate",
        "-ec", SEED_WRAPPER, "provisioning", *args,
    ]


def build_publisher_command(env: Mapping[str, str], contract_id: str) -> list[str]:
    """ensure-scoped-member for the disposable CI publisher, bound to one contract. The publisher is a separate
    Dex identity: not the operator, not the author, and not the seed's login-less derived publisher."""
    issuer = env.get("DEX_ISSUER") or DEFAULT_ISSUER
    if issuer != DEFAULT_ISSUER:
        raise SystemExit("the CI publisher requires the exact synthetic issuer")
    try:
        resource = str(uuid.UUID(contract_id))
    except ValueError:
        raise SystemExit("the publisher is bound to a contract ID, which is not a UUID") from None
    publisher = user_id(env, "E2E_PUBLISHER_DEX_USER_ID")
    taken = {user_id(env), user_id(env, "E2E_AUTHOR_DEX_USER_ID"), *seed_identities(env).values()}
    if publisher in taken:
        raise SystemExit("the CI publisher must be a separate identity")
    return [
        "docker", "compose", "run", "--rm", "--no-deps",
        "-e", "RELAYFORGE_PROVISIONING_PROFILE=ci",
        "-e", f"RELAYFORGE_PROVISIONING_ISSUERS={issuer}",
        "-e", "RELAYFORGE_ENV=ci",
        "--entrypoint", "/bin/sh",
        "migrate",
        "-ec", WRAPPER, "provisioning",
        "ensure-scoped-member", "--profile", "ci", "--issuer", issuer,
        "--dex-user-id", publisher, "--email", PUBLISHER_EMAIL,
        "--workspace", WORKSPACE, "--role", "publisher",
        "--resource-id", resource, "--ttl-minutes", str(PUBLISHER_TTL_MINUTES),
    ]


def seed_publish_fixture(
    engineer: "Api", source_contract_id: str, run: Callable[[list[str]], int],
    env: Mapping[str, str],
) -> dict[str, str]:
    """A disposable contract with a current draft, published later by the browser as the scoped publisher.

    The engineer drafts it through the API from the content of the already published demo contract (api_021), so it
    is a valid, publishable draft. The publisher gets contract:publish on this one contract only."""
    source = expect_status("read the demo contract (api_027)", engineer.call("GET", f"/v1/contracts/{source_contract_id}"), 200)
    revision = source.get("latest_published_revision_id")
    if not revision:
        raise SystemExit("the demo contract has no published revision to copy")
    content = expect_status(
        "read the published revision (api_024)",
        engineer.call("GET", f"/v1/contracts/{source_contract_id}/revisions/{revision}"), 200,
    )
    draft = {key: content[key] for key in DRAFT_FIELDS}
    created = expect_status(
        "draft the disposable contract (api_021)",
        engineer.call("POST", "/v1/contracts", {"name": f"CI publish check {uuid.uuid4().hex[:12]}", "draft": draft}), 201,
    )
    contract_id = str(uuid.UUID(created["id"]))
    if not created.get("draft_revision_id"):
        raise SystemExit("the disposable contract has no current draft")
    status = run(build_publisher_command(env, contract_id))
    if status:
        raise SystemExit(f"provisioning the CI publisher failed (exit {status})")
    return {"E2E_PUBLISH_CONTRACT_ID": contract_id}


def write_baseline_output() -> Path:
    """The customer's existing baseline process, run over the exact example files, writes the baseline output that
    the shadow run compares against. It is an independent program (examples/.../baseline.py), not RelayForge."""
    data = EXAMPLE / "data"
    out = data / "baseline_result.json"
    subprocess.run(  # noqa: S603 (fixed interpreter and repository paths)
        [sys.executable, str(EXAMPLE / "baseline" / "baseline.py"),
         "--settlement", str(data / "settlement_2026-12-01.csv"), "--ledger", str(data / "ledger_2026-12-01.csv"),
         "--output", str(out)],
        check=True,
    )
    return out


def not_available(report: Mapping[str, object]) -> list[str]:
    steps = report.get("steps")
    if not isinstance(steps, dict):
        return ["the provisioning result has no steps"]
    return [f"{name}: {step.get('reason', 'no reason')}" for name, step in sorted(steps.items())
            if isinstance(step, dict) and step.get("status") == "NOT_AVAILABLE"]


def wait_for_run(base: str, user: str, password: str, run_id: str, timeout: int) -> dict[str, object]:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from check_ci_identity import login  # noqa: PLC0415

    opener, _ = login(base, user, password)
    deadline = time.monotonic() + timeout
    while True:
        try:
            with opener.open(f"{base}/v1/runs/{run_id}", timeout=30) as response:
                run = json.load(response)
        except urllib.error.HTTPError as err:
            raise SystemExit(f"reading the run failed: HTTP {err.code}") from None
        if run.get("status") in TERMINAL:
            return dict(run)
        if time.monotonic() >= deadline:
            raise SystemExit(f"the run is still {run.get('status')} after {timeout} seconds")
        time.sleep(3)


def load_workflow():
    """The demo's run body (goal and input names) from the backend module that defines it, loaded from its file so
    that this script needs no installed dependencies."""
    import importlib.util  # noqa: PLC0415

    path = ROOT / "backend/src/relayforge/application/provisioning/settlement_workflow.py"
    spec = importlib.util.spec_from_file_location("relayforge_settlement_workflow", path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


class Api:
    """The public API as a browser client: cookie session, CSRF header, Origin and a fresh Idempotency-Key."""

    def __init__(self, base: str, user: str, password: str) -> None:
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        from check_ci_identity import login  # noqa: PLC0415

        self.base = base
        self.opener, self.jar = login(base, user, password)

    def call(self, method: str, path: str, body: object | None = None) -> tuple[int, dict]:
        headers = {"Origin": self.base}
        if method != "GET":
            csrf = next((c.value for c in self.jar if c.name == "__Host-rf_csrf"), None)
            if not csrf:
                raise SystemExit("no CSRF cookie was issued")
            headers.update({"X-CSRF-Token": csrf, "Idempotency-Key": str(uuid.uuid4()), "Content-Type": "application/json"})
        data = None if body is None else json.dumps(body).encode()
        request = urllib.request.Request(f"{self.base}{path}", data=data, method=method, headers=headers)  # noqa: S310
        try:
            with self.opener.open(request, timeout=30) as response:
                return response.status, json.load(response)
        except urllib.error.HTTPError as err:
            try:
                return err.code, json.load(err)
            except ValueError:
                return err.code, {}


def expect_status(label: str, got: tuple[int, dict], *accepted: int) -> dict:
    status, body = got
    if status not in accepted:
        code = body.get("code") if isinstance(body, dict) else None
        raise SystemExit(f"{label}: HTTP {status} {code or ''}".strip())
    return body


def pause_then_resume(operator: Api, run_id: str, *, timeout: float = 120.0, poll: float = 1.0) -> None:
    """PAUSE, wait until the worker has applied it, then RESUME with the control revision of that moment (api_043).

    The control revision changes when the worker applies the PAUSE. A RESUME that carries the revision read before
    that is accepted by the API and then REJECTED by the worker as STALE_REVISION, which leaves the run PAUSED."""
    expect_status("pause the run (api_043)", operator.call(
        "POST", f"/v1/runs/{run_id}/commands", {"type": "PAUSE", "payload": {"reason": "CI steering check"}}), 202)
    deadline = time.monotonic() + timeout
    while True:
        run = expect_status("read the run", operator.call("GET", f"/v1/runs/{run_id}"), 200)
        if run.get("status") == "PAUSED" or run.get("status") in TERMINAL:
            break
        if time.monotonic() >= deadline:
            raise SystemExit(f"the run is still {run.get('status')} and not PAUSED after {timeout:.0f} seconds")
        time.sleep(poll)
    # The run does not show its control revision. A stale one makes the server state the current one (409).
    status, answer = operator.call(
        "POST", f"/v1/runs/{run_id}/commands",
        {"type": "RESUME", "expected_control_revision": 0, "payload": {}})
    if status == 409:
        current = (answer.get("details") or {}).get("current_control_revision")
        if not isinstance(current, int):
            raise SystemExit("resume the run (api_043): HTTP 409 without a current control revision")
        status, answer = operator.call(
            "POST", f"/v1/runs/{run_id}/commands",
            {"type": "RESUME", "expected_control_revision": current, "payload": {}})
    expect_status("resume the run (api_043)", (status, answer), 202)


def seed_l1_fixtures(
    operator: Api, shadow_run_id: str, wait: Callable[[str], dict], *, author_connector_body: dict | None = None,
) -> dict[str, str]:
    """Disposable L1 fixtures through the API. Returns the GITHUB_ENV entries. Any refusal stops the seed."""
    shadow = expect_status("read the seed run", operator.call("GET", f"/v1/runs/{shadow_run_id}"), 200)
    flow = load_workflow()
    body = flow.run_body(shadow["contract_revision_id"])

    def admit(label: str) -> str:
        accepted = expect_status(f"admit the {label} run (api_040)", operator.call("POST", "/v1/runs", body), 202)
        return str(uuid.UUID(accepted["run_id"]))

    # 1. Steering: pause, then resume, on a disposable deterministic shadow run (api_043).
    steer = admit("steering")
    pause_then_resume(operator, steer)
    final = wait(steer)
    print(f"steering run {steer}: {final.get('status')}")

    # 2. Cancellation of a second disposable shadow run (api_044).
    cancel = admit("cancellation")
    expect_status("cancel the second run (api_044)", operator.call(
        "POST", f"/v1/runs/{cancel}/cancel", {"reason": "CI cancellation check"}), 202)
    print(f"cancellation run {cancel}: cancel accepted")

    entries = {"E2E_ALLOW_MUTATION": "1", "E2E_COMMAND_RUN_ID": steer, "E2E_CANCEL_RUN_ID": cancel}
    if author_connector_body is not None:
        entries["E2E_CONNECTOR_JSON"] = json.dumps(author_connector_body, separators=(",", ":"))
        # The browser spec binds the fixed READ capability to the revision it registers (provisioning entry point).
        entries["E2E_BIND_SQL_READ"] = "1"
    return entries


def seed_demo_workspace(env: Mapping[str, str], timeout: int) -> int:
    github_env = env.get("GITHUB_ENV")
    password = env.get("E2E_PASSWORD", "")
    user = env.get("E2E_USER", "")
    if not (user and password):
        raise SystemExit("E2E_USER and E2E_PASSWORD are required to read the run")
    write_baseline_output()
    result = subprocess.run(  # noqa: S603 (fixed Docker command and validated UUIDs)
        build_seed_command(env, wait_seconds=timeout), check=False, capture_output=True, text=True
    )
    if result.returncode:
        print(result.stderr.strip() or "ensure-demo-workspace failed", file=sys.stderr)
        return result.returncode
    report = json.loads(result.stdout)
    missing = not_available(report)
    if missing:
        print("ensure-demo-workspace reported NOT_AVAILABLE steps:\n  " + "\n  ".join(missing), file=sys.stderr)
        return 3
    run_id = str(uuid.UUID(str(report["shadow_run_id"])))
    run = wait_for_run(env.get("E2E_BASE_URL", "http://localhost:8080"), user, password, run_id, timeout)
    print(f"shadow run {run_id}: {run.get('status')} ({run.get('status_reason')})")
    if run.get("status") != "COMPLETED":
        return 3
    contract = report["steps"]["contract_draft"]["contract_id"]  # type: ignore[index]
    evaluation = report["steps"].get("evaluation_run", {})  # type: ignore[union-attr]
    activation = report["steps"].get("activation", {})  # type: ignore[union-attr]
    print(f"evaluation run: {evaluation.get('state')} verdict={evaluation.get('verdict')}")
    print(f"activation: {activation.get('status')} {activation.get('reason', '')}")
    base = env.get("E2E_BASE_URL", "http://localhost:8080")
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from check_ci_identity import example_connector_body  # noqa: PLC0415

    fixtures = seed_l1_fixtures(
        Api(base, user, password), run_id, lambda rid: wait_for_run(base, user, password, rid, timeout),
        author_connector_body=example_connector_body(),
    )
    author_user, author_password = env.get("E2E_AUTHOR_USER", ""), env.get("E2E_AUTHOR_PASSWORD", "")
    if not (author_user and author_password and env.get("E2E_PUBLISHER_DEX_USER_ID")):
        raise SystemExit("E2E_AUTHOR_USER, E2E_AUTHOR_PASSWORD and E2E_PUBLISHER_DEX_USER_ID are required (make_dex_identity.py)")
    fixtures.update(seed_publish_fixture(
        Api(base, author_user, author_password), str(contract),
        lambda command: subprocess.run(command, check=False, capture_output=True).returncode,  # noqa: S603 (fixed command)
        env,
    ))
    if github_env:
        lines = f"E2E_SHADOW_RUN_ID={run_id}\nE2E_DEMO_CONTRACT_ID={contract}\n"
        lines += "".join(f"{key}={value}\n" for key, value in fixtures.items())
        if evaluation.get("eval_run_id"):
            lines += f"E2E_EVAL_RUN_ID={uuid.UUID(str(evaluation['eval_run_id']))}\n"
        with open(github_env, "a", encoding="utf-8") as destination:
            destination.write(lines)
    return 0


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--workspace-isolation", action="store_true")
    parser.add_argument("--with-connector-author", action="store_true")
    parser.add_argument("--with-auditor", action="store_true")
    parser.add_argument("--register-sql-revision", type=uuid.UUID)
    parser.add_argument("--seed-demo-workspace", action="store_true")
    parser.add_argument("--timeout", type=int, default=300, help="seconds to wait for validation and the run")
    args = parser.parse_args()
    env = os.environ
    if args.seed_demo_workspace:
        return seed_demo_workspace(env, args.timeout)
    if args.register_sql_revision:
        command = build_command(env, connector_author=True)
        index = command.index("ensure-member")
        command[index] = "register-ci-sql-read"
        role_index = command.index("--role")
        command[role_index:] = ["--revision-id", str(args.register_sql_revision)]
        return subprocess.run(command, check=False).returncode  # noqa: S603 (fixed command)
    if (args.with_connector_author or args.with_auditor) and not args.workspace_isolation:
        parser.error("--with-connector-author and --with-auditor require --workspace-isolation")
    author_command = build_command(env, connector_author=True) if args.with_connector_author else None
    auditor_command = build_command(env, auditor=True) if args.with_auditor else None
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
    for command in (author_command, auditor_command):
        if command:
            status = subprocess.run(command, check=False).returncode  # noqa: S603 (fixed command)
            if status:
                return status
    return 0


if __name__ == "__main__":
    sys.exit(main())
