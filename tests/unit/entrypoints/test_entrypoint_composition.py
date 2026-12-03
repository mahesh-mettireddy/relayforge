"""Composition root checks: every entrypoint fails closed on missing configuration and names the setting,
the API and relay images never import the worker-only stack, and the worker registers what the relay starts."""
import importlib.util
import os
import subprocess
import sys
from pathlib import Path

import pytest
from temporalio import activity, workflow

from relayforge.entrypoints.api import ApiConfigError, ApiSettings
from relayforge.infrastructure.db.dsn import ConfigError, assert_least_privilege_role
from relayforge.infrastructure.identity.config import IdentityConfigError, IdentitySettings
from relayforge.infrastructure.outbox.relay import SIGNAL_KINDS, START_KINDS
from relayforge.worker.activities.activation_sweep import ActivationSweepActivities
from relayforge.worker.activities.deterministic import DeterministicActivities
from relayforge.worker.activities.dispatch import DispatchActivities
from relayforge.worker.activities.eval_run import EvalActivities
from relayforge.worker.activities.planner import PlannerActivities
from relayforge.worker.activities.reconcile import ReconcileActivities, ReconcileConfig
from relayforge.worker.activities.run_lifecycle import RunActivities
from relayforge.worker.activities.shadow import ShadowActivities
from relayforge.worker.activities.shadow_explain import ShadowExplainActivities
from relayforge.worker.activities.validation import ValidationActivities
from relayforge.worker.registry import build_registry
from relayforge.worker.workflows import reconciliation as reconciliation_wf
from relayforge.worker.workflows import run as run_wf
from relayforge.worker.workflows import validation as validation_wf

HAS_WORKER_EXTRA = all(importlib.util.find_spec(m) for m in ("presidio_analyzer", "spacy"))
ENTRYPOINTS = ("migrate", "api", "relay", "worker", "retention")


def _run(module: str, env: dict[str, str]) -> subprocess.CompletedProcess[str]:
    clean = {"PATH": os.environ.get("PATH", ""), "HOME": os.environ.get("HOME", "/tmp"), "PYTHONUTF8": "1"}  # noqa: S108
    return subprocess.run(  # noqa: S603
        [sys.executable, "-m", f"relayforge.entrypoints.{module}"],
        env={**clean, **env},
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )


@pytest.fixture()
def secrets_dir(tmp_path: Path) -> Path:
    for name in ("pg_relay", "pg_worker", "gateway_hs256"):
        (tmp_path / name).write_text("s3cretvalue", encoding="utf-8")
    return tmp_path


def _case(module: str, env: dict[str, str], variable: str) -> None:
    done = _run(module, env)
    assert done.returncode != 0, f"{module} started without {variable}"
    assert variable in done.stderr, f"{module}: stderr does not name {variable}: {done.stderr[-300:]}"
    assert "s3cretvalue" not in done.stderr + done.stdout


@pytest.mark.parametrize(
    ("module", "variable"),
    [("migrate", "RELAYFORGE_MIGRATE_DSN"), ("api", "RELAYFORGE_API_DSN"), ("retention", "RELAYFORGE_RETENTION_ADMIN_DSN")],
)
def test_entrypoint_without_configuration_exits_non_zero_and_names_the_variable(module: str, variable: str) -> None:
    _case(module, {}, variable)


def test_api_names_the_next_missing_identity_variable() -> None:
    _case("api", {"RELAYFORGE_API_DSN": "host=127.0.0.1 dbname=x user=rf_api"}, "RF_ALLOWED_ORIGINS")


@pytest.mark.parametrize(
    ("env", "variable"),
    [
        ({}, "RELAYFORGE_PG_HOST"),
        ({"RELAYFORGE_PG_HOST": "h"}, "RELAYFORGE_PG_DATABASE"),
        ({"RELAYFORGE_PG_HOST": "h", "RELAYFORGE_PG_DATABASE": "d"}, "TEMPORAL_TASK_QUEUE"),
        ({"RELAYFORGE_PG_HOST": "h", "RELAYFORGE_PG_DATABASE": "d", "TEMPORAL_TASK_QUEUE": "q"}, "TEMPORAL_ADDRESS"),
    ],
)
def test_relay_names_each_missing_variable_in_turn(secrets_dir: Path, env: dict[str, str], variable: str) -> None:
    _case("relay", {"RELAYFORGE_SECRETS_DIR": str(secrets_dir), **env}, variable)


def test_relay_without_its_secret_file_names_the_secret(tmp_path: Path) -> None:
    _case("relay", {"RELAYFORGE_SECRETS_DIR": str(tmp_path)}, "pg_relay")


@pytest.mark.skipif(not HAS_WORKER_EXTRA, reason="the worker extra is not installed")
@pytest.mark.parametrize(
    ("env", "variable"),
    [
        ({}, "TEMPORAL_TASK_QUEUE"),
        ({"TEMPORAL_TASK_QUEUE": "q"}, "TEMPORAL_ADDRESS"),
        ({"TEMPORAL_TASK_QUEUE": "q", "TEMPORAL_ADDRESS": "a:1"}, "GATEWAY_URL"),
        ({"TEMPORAL_TASK_QUEUE": "q", "TEMPORAL_ADDRESS": "a:1", "GATEWAY_URL": "http://g"}, "RELAYFORGE_PG_HOST"),
    ],
)
def test_worker_names_each_missing_variable_in_turn(secrets_dir: Path, env: dict[str, str], variable: str) -> None:
    _case("worker", {"RELAYFORGE_SECRETS_DIR": str(secrets_dir), **env}, variable)


# ---- image import sets: the API image has no worker extra, the relay shares it
_PROBE = (
    "import importlib, sys\n"
    "importlib.import_module(sys.argv[1])\n"
    "banned = set(sys.argv[2].split(','))\n"
    "print(sorted(n for n in sys.modules if n.split('.')[0] in banned))\n"
)


@pytest.mark.parametrize(
    ("module", "banned"),
    [
        ("relayforge.entrypoints.api", "presidio_analyzer,presidio_anonymizer,spacy,mcp,temporalio"),
        ("relayforge.entrypoints.relay", "presidio_analyzer,presidio_anonymizer,spacy,mcp"),
    ],
)
def test_api_and_relay_import_sets_exclude_presidio_spacy_and_mcp(module: str, banned: str) -> None:
    done = subprocess.run(  # noqa: S603
        [sys.executable, "-c", _PROBE, module, banned], capture_output=True, text=True, timeout=120, check=False
    )
    assert done.returncode == 0, done.stderr[-400:]
    assert done.stdout.strip() == "[]", f"{module} loaded {done.stdout.strip()}"


# ---- least privilege and identity settings
def test_role_check_names_the_role_without_a_password(monkeypatch: pytest.MonkeyPatch) -> None:
    class Conn:
        def __init__(self, row: tuple[str, bool, bool]) -> None:
            self.row = row

        def __enter__(self) -> "Conn":
            return self

        def __exit__(self, *a: object) -> None:
            return None

        def execute(self, *_a: object) -> "Conn":
            return self

        def fetchone(self) -> tuple[str, bool, bool]:
            return self.row

        def rollback(self) -> None:
            return None

    import psycopg

    for row, text in [
        (("rf_admin", True, True), "expected rf_api"),
        (("rf_api", True, False), "superuser"),
        (("rf_api", False, True), "BYPASSRLS"),
    ]:
        monkeypatch.setattr(psycopg, "connect", lambda *_a, _row=row, **_k: Conn(_row))
        with pytest.raises(ConfigError, match=text) as err:
            assert_least_privilege_role("host=x password=hunter2", "rf_api")
        assert "hunter2" not in str(err.value)
    monkeypatch.setattr(psycopg, "connect", lambda *_a, **_k: Conn(("rf_api", False, False)))
    assert_least_privilege_role("host=x", "rf_api")


def _identity_env(tmp_path: Path) -> dict[str, str]:
    (tmp_path / "key").write_bytes(b"k" * 40)
    (tmp_path / "secret").write_text("client-secret", encoding="utf-8")
    return {
        "RF_OIDC_ISSUER": "http://i", "RF_OIDC_CLIENT_ID": "c", "RF_OIDC_JWKS_URI": "http://j",
        "RF_OIDC_AUTHORIZATION_ENDPOINT": "http://a", "RF_OIDC_TOKEN_ENDPOINT": "http://t",
        "RF_OIDC_REDIRECT_URI": "http://r", "RF_ALLOWED_ORIGINS": "http://o",
        "RF_SESSION_SIGNING_KEY_FILE": str(tmp_path / "key"), "RF_OIDC_CLIENT_SECRET_FILE": str(tmp_path / "secret"),
    }


def test_unreadable_identity_files_and_numbers_name_the_setting(tmp_path: Path) -> None:
    env = _identity_env(tmp_path)
    assert IdentitySettings.from_env(env).issuer == "http://i"
    with pytest.raises(IdentityConfigError, match="RF_SESSION_SIGNING_KEY_FILE") as err:
        IdentitySettings.from_env({**env, "RF_SESSION_SIGNING_KEY_FILE": str(tmp_path / "missing")})
    assert str(tmp_path) not in str(err.value)
    with pytest.raises(IdentityConfigError, match="RF_SESSION_IDLE_SECONDS"):
        IdentitySettings.from_env({**env, "RF_SESSION_IDLE_SECONDS": "soon"})


def test_api_settings_still_name_the_dsn() -> None:
    with pytest.raises(ApiConfigError, match="RELAYFORGE_API_DSN"):
        ApiSettings.from_env({})


# ---- the worker registers every activity and workflow that the others call or start
def _registry():  # type: ignore[no-untyped-def]
    return build_registry(
        reconcile=ReconcileActivities("host=x", None, ReconcileConfig("q")),  # type: ignore[arg-type]
        run=RunActivities("host=x"),
        planner=PlannerActivities(None, None, None, budget=None),  # type: ignore[arg-type]
        shadow=ShadowActivities(None, None, None),  # type: ignore[arg-type]
        shadow_explain=ShadowExplainActivities("host=x", None, None),  # type: ignore[arg-type]
        deterministic=DeterministicActivities("dsn"),
        validation=ValidationActivities("host=x", None),  # type: ignore[arg-type]
        eval_run=EvalActivities(None, None, None),  # type: ignore[arg-type]
        activation=ActivationSweepActivities(None, list),  # type: ignore[arg-type]
        actions=DispatchActivities(None),  # type: ignore[arg-type]
    )


RUN_ACTIVITY_CONSTANTS = (
    "START", "APPLY", "LIMITS", "SETTLE_PAUSE", "SETTLE_CANCEL", "NEXT_STEP", "EXECUTE_STEP", "BEGIN_PLAN",
    "COMPLETE_PLAN", "FINISH", "PLANNER",
)
# Kinds the relay can start whose workflow does not exist yet. Adding the workflow means removing the name here.
START_KINDS_WITHOUT_WORKFLOW: dict[str, str] = {}  # TASK-41 registers EvalRunWorkflow and ActionReconciliationWorkflow


def test_every_activity_a_workflow_calls_is_registered_on_the_worker() -> None:
    registered = {activity._Definition.must_from_callable(fn).name for fn in _registry().activities}
    called = {getattr(run_wf, c) for c in RUN_ACTIVITY_CONSTANTS}
    called |= {reconciliation_wf.SWEEP_ACTIVITY, reconciliation_wf.RECOVER_ACTIVITY}
    called |= {validation_wf.PREPARE_ACTIVITY, validation_wf.RUN_CHECKS_ACTIVITY, validation_wf.FINALIZE_ACTIVITY}
    assert called <= registered, sorted(called - registered)


def test_every_workflow_the_relay_can_start_is_registered_or_listed_as_not_implemented() -> None:
    registered = {workflow._Definition.must_from_class(w).name for w in _registry().workflows}
    wanted = {kind: name for kind, name in START_KINDS.items() if kind not in START_KINDS_WITHOUT_WORKFLOW}
    assert {n for n in wanted.values()} <= registered, sorted(set(wanted.values()) - registered)
    assert {k: START_KINDS[k] for k in START_KINDS_WITHOUT_WORKFLOW} == START_KINDS_WITHOUT_WORKFLOW
    assert not set(START_KINDS_WITHOUT_WORKFLOW.values()) & registered
    assert set(SIGNAL_KINDS) and "RunWorkflow" in registered


def test_every_entrypoint_module_exists() -> None:
    for name in ENTRYPOINTS:
        assert importlib.util.find_spec(f"relayforge.entrypoints.{name}") is not None
