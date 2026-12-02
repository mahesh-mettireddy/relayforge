"""Fixtures of the context engine integration suite (TASK-25).

Real PostgreSQL (production Alembic revisions, service roles), real Presidio with the pinned spaCy model, and the
real Pi gateway process (`reasoning-worker/dist/main.js`, no provider key). A missing database, model or gateway
build is an error, never a skip. Synthetic data only.
"""

import importlib.util
import json
import os
import secrets
import socket
import subprocess
import sys
import time
import urllib.request
import uuid
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import psycopg
import pytest

ROOT = Path(__file__).resolve().parents[3]
SECURITY = ROOT / "tests" / "security"
sys.path.insert(0, str(SECURITY))

from dbseed import h, ins, seed_tenant, u  # noqa: E402

from relayforge.application.context.tokens import STRATEGY_BYTES_DIV3  # noqa: E402

# Reuse the production-schema database fixture of the security suite instead of copying it.
_spec = importlib.util.spec_from_file_location("security_conftest", SECURITY / "conftest.py")
assert _spec and _spec.loader
_sec = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_sec)
env = _sec.env

GATEWAY_DIR = ROOT / "reasoning-worker"


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


@pytest.fixture(scope="session")
def privacy():  # type: ignore[no-untyped-def]
    from relayforge.infrastructure.privacy import PresidioPrivacyFilter

    return PresidioPrivacyFilter.create()


@pytest.fixture(scope="session")
def gateway(tmp_path_factory):  # type: ignore[no-untyped-def]
    """The real gateway process. The signing secret is random per session and lives in a 0600 file."""
    main = GATEWAY_DIR / "dist" / "main.js"
    assert main.exists(), "build the gateway first: (cd reasoning-worker && npm ci && npm run build)"
    secret = secrets.token_bytes(48)
    secret_file = tmp_path_factory.mktemp("gw") / "token-secret"
    secret_file.write_bytes(secret)
    secret_file.chmod(0o600)
    port = free_port()
    proc_env = {
        "PATH": os.environ["PATH"],
        "PORT": str(port),
        "GATEWAY_TOKEN_SECRET_FILE": str(secret_file),
        "GATEWAY_ALLOWED_SUBJECTS": "worker-1",
    }  # no MODEL_PROVIDER_KEY_FILE: no provider credential exists
    proc = subprocess.Popen(["node", str(main)], env=proc_env, stdout=subprocess.PIPE, stderr=subprocess.PIPE)  # noqa: S603, S607
    url = f"http://127.0.0.1:{port}"
    deadline = time.time() + 20
    while True:
        try:
            urllib.request.urlopen(url + "/health/live", timeout=1).read()  # noqa: S310
            break
        except OSError:
            assert proc.poll() is None and time.time() < deadline, "gateway did not start"
            time.sleep(0.2)
    ready = json.loads(urllib.request.urlopen(url + "/health/ready", timeout=2).read())  # noqa: S310
    assert ready["provider_credential"] == "absent" and ready["model_available"] is False
    yield SimpleNamespace(url=url, secret=secret, port=port)
    proc.terminate()
    proc.wait(timeout=10)


@pytest.fixture()
def connect(env):  # type: ignore[no-untyped-def]
    """Connection factory that runs as rf_worker, the role the planner uses."""

    @asynccontextmanager
    async def _conn():  # type: ignore[no-untyped-def]
        async with await psycopg.AsyncConnection.connect(env.dsn["rf_worker"]) as c:
            yield c

    _conn.dsn = env.dsn["rf_worker"]  # type: ignore[attr-defined]
    return _conn


@pytest.fixture()
def scenario(env):  # type: ignore[no-untyped-def]
    """Factory: one tenant with a published contract, an APPROVED profile and prompt, a run and a PLAN step."""

    def make(
        *,
        limit: int = 8192,
        destination: str = "CONFIDENTIAL",
        entities: tuple[tuple[str, str, str, dict | str], ...] = (("invoice", "DOC-1", "INTERNAL", {"amount": "50000.00", "currency": "INR"}),),
        spec: dict | None = None,
        allowlist: dict | None = None,
        capability: bool = True,
        mandatory: tuple[str, ...] = (),
        token_limit: int | None = 1_000_000,
        capability_versioned: bool = True,
        planned: bool = True,
        all_budgets: bool = False,
    ) -> SimpleNamespace:
        with psycopg.connect(env.dsn["rf_admin"]) as c:
            s = seed_tenant(c, "ctx")
            t, now = s.tenant, datetime.now(UTC)
            template, prompt, profile, policy, privacy_v = u(), u(), u(), u(), u()
            body = b"You are the RelayForge planner. Return one structured proposal."
            ins(c, "artifacts", tenant_id=t, id=template, kind="PROMPT_TEMPLATE", content_type="text/plain", byte_size=len(body),
                checksum_sha256=h(), sensitivity="INTERNAL", storage_ref=f"pg:{template}", retention_class="ret:artifact",
                state="ACTIVE", created_by=s.maker)
            ins(c, "artifact_blobs", tenant_id=t, artifact_id=template, content=body)
            ver = dict(tenant_id=t, name="ctx", version_no=1, author=s.maker, lifecycle="APPROVED")
            ins(c, "prompt_versions", id=prompt, fingerprint=h(), template_ref=template, variables_schema={}, **ver)
            ins(c, "model_profiles", id=profile, fingerprint=h(), provider="none", model_id="none", capabilities={},
                context_limit_tokens=limit, max_output_tokens=2048, tokenizer_strategy=STRATEGY_BYTES_DIV3,
                cost_state="UNKNOWN", allowed_destination_class=destination, secret_ref={"provider": "none"}, **ver)
            ins(c, "policy_versions", id=policy, fingerprint=h(), rules={}, **ver)
            ins(c, "privacy_versions", id=privacy_v, fingerprint=h(), classification_rules={}, recognizer_config={},
                destination_allowlist=[], **ver)
            contract, crev = u(), u()
            ins(c, "contracts", tenant_id=t, id=contract, name="ctx-contract", created_by=s.maker)
            graph = {"context": {"field_allowlist": allowlist or {"invoice": ["amount", "currency"]}, "constraints": ["read only"]}}
            ins(c, "contract_revisions", tenant_id=t, id=crev, contract_id=contract, revision_no=1, state="PUBLISHED",
                input_schema={}, output_schema={}, business_assertions={}, budgets={}, default_mode="shadow", approval_policy={},
                evaluation_requirements={}, step_graph=graph, prompt_version_id=prompt, model_profile_id=profile,
                policy_version_id=policy, privacy_version_id=privacy_v, content_hash=h(), published_at=now, published_by=s.maker)
            cap = u()
            if capability:
                ins(c, "capabilities", tenant_id=t, id=cap, connector_revision_id=s.connector_rev, capability_key="records.read",
                    capability_version=1, descriptor={"input_schema": {"type": "object", "properties": {"id": {"type": "string"}}}},
                    descriptor_hash=h(), effect_class="READ", risk_class="LOW", idempotency_support="NONE",
                    reconcile_support="NONE", external_fencing="NONE", credential_class="READ")
                ins(c, "contract_revision_capabilities", tenant_id=t, contract_revision_id=crev, capability_id=cap)
                if capability_versioned:
                    ins(c, "dependency_versions", tenant_id=t, dep_type="CAPABILITY", dep_id=cap, current_revision_no=1, state="CURRENT")
            ins(c, "dependency_versions", tenant_id=t, dep_type="POLICY", dep_id=policy, current_revision_no=1, state="CURRENT")
            ins(c, "dependency_versions", tenant_id=t, dep_type="CONTRACT", dep_id=contract, current_revision_no=1, state="CURRENT")
            ids: dict[str, uuid.UUID] = {}
            for etype, key, cls, value in entities:
                eid = u()
                ids[key] = eid
                ins(c, "entities", tenant_id=t, id=eid, entity_type=etype, external_key=key, current_revision_no=1, classification=cls)
                if isinstance(value, str):  # raw JSON text, to keep numeric literals exact
                    c.execute("INSERT INTO entity_revisions (tenant_id, entity_id, revision_no, value, value_hash, provenance, "
                              "verification_state, lifecycle) VALUES (%s, %s, 1, %s::jsonb, %s, %s::jsonb, 'VERIFIED', 'CURRENT')",
                              (t, eid, value, h(), json.dumps({"locator": f"{etype}/{key}"})))
                else:
                    ins(c, "entity_revisions", tenant_id=t, entity_id=eid, revision_no=1, value=value, value_hash=h(), provenance={"locator": f"{etype}/{key}"},
                        verification_state="VERIFIED", lifecycle="CURRENT")
            run, step = u(), u()
            ins(c, "runs", tenant_id=t, id=run, workflow_id=f"rf-run-{t}-{run}", contract_revision_id=crev, mode="shadow",
                status="PLANNING" if planned else "QUEUED", goal="Find the invoices that have no matching payment",
                submission_operation="POST /v1/runs", submission_key=f"{s.maker}:ctx-{run}", request_hash=h(),
                requested_by=s.maker, current_plan_revision=1 if planned else None, command_seq_next=1)
            if token_limit is not None:  # the planner reserves tokens before every call; no row refuses it
                ins(c, "run_budgets", tenant_id=t, run_id=run, kind="TOKENS", limit_value=token_limit, ceiling=token_limit)
            if all_budgets:  # what the run workflow reserves besides tokens
                for kind, limit in (("COST", 1000), ("WALL_TIME_MS", 3_600_000), ("STEPS", 100), ("MODEL_CALLS", 10),
                                    ("TOOL_CALLS", 100), ("RETRIES", 10), ("OUTPUT_BYTES", 1_000_000)):
                    ins(c, "run_budgets", tenant_id=t, run_id=run, kind=kind, limit_value=limit, ceiling=limit * 2,
                        currency="USD" if kind == "COST" else None)
            if not planned:  # the run workflow writes the plan revision and the PLAN step itself
                c.commit()
                return SimpleNamespace(tenant=t, run=run, step=None, entities=ids, capability=cap, policy=policy,
                                       profile=profile, contract=contract, maker=s.maker)
            ins(c, "plan_revisions", tenant_id=t, id=u(), run_id=run, revision_no=1, goal_revision=1, plan={}, plan_hash=h(),
                created_by_kind="PLANNER")
            sp = dict(spec or {})
            sp.setdefault("entities", {str(i): 1 for i in ids.values()})
            sp.setdefault("mandatory_entities", [str(ids[k]) for k in mandatory])
            ins(c, "steps", tenant_id=t, id=step, run_id=run, plan_revision_no=1, step_no=1, kind="PLAN", state="ACTIVE",
                expected_versions=sp)
            c.commit()
        return SimpleNamespace(tenant=t, run=run, step=step, entities=ids, capability=cap, policy=policy, profile=profile,
                               contract=contract, maker=s.maker)

    return make


def admin_exec(env, query: str, params: tuple = ()) -> list:  # type: ignore[no-untyped-def]
    with psycopg.connect(env.dsn["rf_admin"]) as c:
        cur = c.execute(query, params)  # type: ignore[arg-type]
        rows = cur.fetchall() if cur.description else []
        c.commit()
        return rows
