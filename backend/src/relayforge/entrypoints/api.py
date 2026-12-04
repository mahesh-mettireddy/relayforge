"""Composition root of the API process (D-A04). Binds concrete adapters to ports.

Configuration comes from the environment. A missing or malformed value stops the process with a message that
names the variable and never prints a value. There is no demo or fallback configuration.

  RELAYFORGE_API_DSN                       PostgreSQL DSN of role rf_api (required)
  RF_OIDC_*, RF_ALLOWED_ORIGINS,
  RF_SESSION_SIGNING_KEY_FILE              identity settings, see infrastructure.identity.config
  RF_API_POOL_MIN / RF_API_POOL_MAX / RF_API_POOL_TIMEOUT_SECONDS
  RF_SSE_POLL_SECONDS / RF_SSE_HEARTBEAT_SECONDS / RF_SSE_RECHECK_SECONDS / RF_SSE_BUFFER_EVENTS
  RF_SSE_MAX_STREAMS_PER_PRINCIPAL / RF_SSE_MAX_STREAMS_PER_TENANT
  RF_API_HOST / RF_API_PORT                bind address, default 0.0.0.0:8000
  RELAYFORGE_EVAL_THRESHOLDS_FILE          the owner's declared evaluation thresholds (JSON). Without it
                                           POST /v1/eval-runs answers 503 SERVICE_UNAVAILABLE.
  RELAYFORGE_APP_VERSION                   recorded in each evaluation run's environment (default "unknown")

The API never runs adapters, Presidio, Temporal or model calls and holds no connector credentials.
"""

import asyncio
import logging
import os
import platform
import sys
from collections.abc import AsyncIterator, Callable, Mapping
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from copy import deepcopy
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import psycopg
from fastapi import Depends, FastAPI

from relayforge.api.administration import build_administration_router
from relayforge.api.artifacts import build_artifacts_router
from relayforge.api.audit import build_audit_router
from relayforge.api.auth.errors import install_error_handlers as install_auth_error_handlers
from relayforge.api.auth.router import Authenticator, build_router
from relayforge.api.connectors import build_connectors_router
from relayforge.api.contracts import build_contracts_router
from relayforge.api.feedback import build_feedback_router
from relayforge.api.governance import (
    build_activations_router,
    build_approvals_router,
    build_evaluations_router,
    build_policies_router,
)
from relayforge.api.grants import build_grants_router
from relayforge.api.health import build_health_router
from relayforge.api.operations import build_operations_router
from relayforge.api.problem import (
    RequestContextMiddleware,
    drop_default_validation_responses,
    install_error_handlers,
    request_id_header,
)
from relayforge.api.profiles import build_profiles_router
from relayforge.api.run_reads import build_run_reads_router
from relayforge.api.runs import build_runs_router
from relayforge.api.stream import EventHub, StreamSettings
from relayforge.application.evaluation.declaration import ThresholdDeclarationError
from relayforge.application.release_profile import ReleaseProfile
from relayforge.infrastructure.approvals import PgApprovalStore
from relayforge.infrastructure.db.activation_api_store import ActivationApiStore
from relayforge.infrastructure.db.admin_store import AdminStore
from relayforge.infrastructure.db.approval_api_store import ApprovalApiStore
from relayforge.infrastructure.db.artifact_store import ArtifactStore
from relayforge.infrastructure.db.audit_store import AuditStore
from relayforge.infrastructure.db.connector_store import ConnectorStore
from relayforge.infrastructure.db.contract_store import ContractStore
from relayforge.infrastructure.db.dsn import ConfigError, assert_least_privilege_role
from relayforge.infrastructure.db.eval_api_store import EvalApiStore, EvalSettings
from relayforge.infrastructure.db.feedback_store import FeedbackStore
from relayforge.infrastructure.db.grant_store import GrantStore
from relayforge.infrastructure.db.ops_store import OpsStore
from relayforge.infrastructure.db.policy_store import PolicyStore, PrivacyStore
from relayforge.infrastructure.db.pool import build_pool
from relayforge.infrastructure.db.profile_store import ModelProfileStore, PromptVersionStore
from relayforge.infrastructure.db.run_read_store import RunReadStore
from relayforge.infrastructure.db.run_store import RunStore
from relayforge.infrastructure.db.run_stream import NotifyListener, StreamReader
from relayforge.infrastructure.evaluation import load_declared_thresholds
from relayforge.infrastructure.evaluation.measurements import load_measurement_set
from relayforge.infrastructure.identity.config import IdentityConfigError, IdentitySettings
from relayforge.infrastructure.identity.jwks import HttpJwksSource, JwksSource, JwksTokenVerifier
from relayforge.infrastructure.identity.sessions import SessionService

log = logging.getLogger("relayforge.api")

COMMON_ERRORS = (401, 403, 404, 429, 500, 503)  # documented on the identity routes included from api/auth


class ApiConfigError(RuntimeError):
    """A required API setting is missing or malformed."""


def _number(env: Mapping[str, str], name: str, default: float, *, minimum: float) -> float:
    raw = env.get(name)
    if raw is None or not raw.strip():
        return default
    try:
        value = float(raw)
    except ValueError:
        raise ApiConfigError(f"{name} must be a number") from None
    if value < minimum:
        raise ApiConfigError(f"{name} must be at least {minimum:g}")
    return value


@dataclass(frozen=True)
class ApiSettings:
    dsn: str
    pool_min: int
    pool_max: int
    pool_timeout: float
    stream: StreamSettings
    host: str
    port: int
    release_profile: ReleaseProfile = ReleaseProfile.STANDARD

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> "ApiSettings":
        env = os.environ if env is None else env
        dsn = env.get("RELAYFORGE_API_DSN", "").strip()
        if not dsn:
            raise ApiConfigError("RELAYFORGE_API_DSN is required")
        pool_min = int(_number(env, "RF_API_POOL_MIN", 1, minimum=1))
        pool_max = int(_number(env, "RF_API_POOL_MAX", 10, minimum=1))
        if pool_max < pool_min:
            raise ApiConfigError("RF_API_POOL_MAX must not be below RF_API_POOL_MIN")
        stream = StreamSettings(
            poll_interval=_number(env, "RF_SSE_POLL_SECONDS", 1.0, minimum=0.05),
            heartbeat_seconds=_number(env, "RF_SSE_HEARTBEAT_SECONDS", 15.0, minimum=0.1),
            recheck_seconds=_number(env, "RF_SSE_RECHECK_SECONDS", 30.0, minimum=0.1),
            buffer_events=int(_number(env, "RF_SSE_BUFFER_EVENTS", 256, minimum=1)),
            max_per_principal=int(_number(env, "RF_SSE_MAX_STREAMS_PER_PRINCIPAL", 5, minimum=1)),
            max_per_tenant=int(_number(env, "RF_SSE_MAX_STREAMS_PER_TENANT", 50, minimum=1)),
        )
        try:
            profile = ReleaseProfile(env.get("RELAYFORGE_RELEASE_PROFILE", ReleaseProfile.STANDARD))
        except ValueError:
            raise ApiConfigError("RELAYFORGE_RELEASE_PROFILE must be standard or l1-shadow") from None
        return cls(
            dsn=dsn,
            release_profile=profile,
            pool_min=pool_min,
            pool_max=pool_max,
            pool_timeout=_number(env, "RF_API_POOL_TIMEOUT_SECONDS", 5.0, minimum=0.1),
            stream=stream,
            host=env.get("RF_API_HOST", "0.0.0.0").strip() or "0.0.0.0",  # noqa: S104 (container bind)
            port=int(_number(env, "RF_API_PORT", 8000, minimum=1)),
        )


def eval_settings_from_env(env: Mapping[str, str]) -> EvalSettings:
    path = (env.get("RELAYFORGE_EVAL_THRESHOLDS_FILE") or "").strip()
    declaration_path = (env.get("RELAYFORGE_EVAL_THRESHOLDS_DECLARATION_FILE") or "").strip()
    app_version = (env.get("RELAYFORGE_APP_VERSION") or "unknown")[:100]
    thresholds = None
    declaration: dict[str, Any] | None = None
    if path:
        # A declaration next to the file (`<name>.declaration.json`) is used when none is named. A file
        # with no declaration is refused: the API does not start (B3-01).
        sibling = Path(path).with_suffix(".declaration.json")
        if not declaration_path and sibling.is_file():
            declaration_path = str(sibling)
        if not declaration_path:
            raise ApiConfigError(
                "RELAYFORGE_EVAL_THRESHOLDS_FILE needs a matching threshold declaration "
                "(RELAYFORGE_EVAL_THRESHOLDS_DECLARATION_FILE or <name>.declaration.json)"
            )
        try:
            thresholds, verified = load_declared_thresholds(Path(path), Path(declaration_path))
            declaration = verified.to_json()
        except ThresholdDeclarationError as exc:
            raise ApiConfigError(f"the evaluation thresholds do not match their declaration: {exc}") from exc
        except (OSError, ValueError, KeyError, TypeError) as exc:
            raise ApiConfigError(
                "RELAYFORGE_EVAL_THRESHOLDS_FILE is not a readable, valid thresholds file"
            ) from exc
    external: dict[str, Any] | None = None
    attestation: dict[str, Any] | None = None
    measurements_dir = (env.get("RELAYFORGE_EVAL_MEASUREMENTS_DIR") or "").strip()
    if measurements_dir:
        try:
            external, attestation = load_measurement_set(Path(measurements_dir), app_version=app_version)
        except (OSError, ValueError) as exc:
            raise ApiConfigError(
                f"RELAYFORGE_EVAL_MEASUREMENTS_DIR is not a verified measurement set: {exc}"
            ) from exc
    return EvalSettings(
        thresholds,
        f"python-{platform.python_version()}",
        app_version,
        declaration,
        external,
        attestation,
    )


def _async_connection(dsn: str) -> Callable[[], AbstractAsyncContextManager["psycopg.AsyncConnection"]]:
    """One connection per approval decision. The approval store opens its own transaction on it."""

    @asynccontextmanager
    async def connect() -> AsyncIterator["psycopg.AsyncConnection"]:
        async with await psycopg.AsyncConnection.connect(dsn, autocommit=False) as conn:
            yield conn

    return connect


def create_app(
    settings: ApiSettings | None = None,
    identity: IdentitySettings | None = None,
    *,
    jwks_source: JwksSource | None = None,
    code_exchange: Callable[[IdentitySettings, str, str], str] | None = None,
    eval_settings: EvalSettings | None = None,
) -> FastAPI:
    """Builds the application. The pool opens at startup, so building it touches no network."""
    settings = settings or ApiSettings.from_env()
    identity = identity or IdentitySettings.from_env()
    pool = build_pool(
        settings.dsn, min_size=settings.pool_min, max_size=settings.pool_max, timeout=settings.pool_timeout
    )
    sessions = SessionService(
        pool.connection,
        idle_seconds=identity.session_idle_seconds,
        absolute_seconds=identity.session_absolute_seconds,
    )
    verifier = JwksTokenVerifier(
        issuer=identity.issuer,
        audience=identity.audience,
        source=jwks_source or HttpJwksSource(identity.jwks_uri),
        algorithms=identity.algorithms,
        leeway_seconds=identity.leeway_seconds,
    )
    auth = Authenticator(
        identity, sessions, verifier, **({"code_exchange": code_exchange} if code_exchange else {})
    )
    store = RunStore(pool.connection, release_profile=settings.release_profile)
    contracts = ContractStore(pool.connection)
    connectors = ConnectorStore(pool.connection)
    grants = GrantStore(pool.connection)
    policies, privacy = PolicyStore(pool.connection), PrivacyStore(pool.connection)
    profiles, prompts = ModelProfileStore(pool.connection), PromptVersionStore(pool.connection)
    run_reads, artifacts = RunReadStore(pool.connection), ArtifactStore(pool.connection)
    audit = AuditStore(pool.connection)
    administration = AdminStore(pool.connection, identity.issuer)
    ops, feedback = OpsStore(pool.connection), FeedbackStore(pool.connection)
    approvals = ApprovalApiStore(pool.connection, PgApprovalStore(_async_connection(settings.dsn)))
    evaluations = EvalApiStore(
        pool.connection, eval_settings if eval_settings is not None else eval_settings_from_env(os.environ)
    )
    activations = ActivationApiStore(pool.connection, release_profile=settings.release_profile)
    reader = StreamReader(pool.connection)
    hub = EventHub(reader, settings.stream, NotifyListener(settings.dsn, lambda: hub.wake()))

    def ready() -> bool:
        try:
            with pool.connection(timeout=1.0) as conn:
                row = conn.execute("SELECT count(*) FROM alembic_version").fetchone()
                conn.rollback()
            return row is not None and row[0] >= 1
        except Exception:  # any failure means not ready, with no detail
            return False

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        await asyncio.to_thread(pool.open, True, settings.pool_timeout * 2)
        hub.start()
        try:
            yield
        finally:
            await hub.stop()
            await asyncio.to_thread(pool.close)

    app = FastAPI(
        title="RelayForge API",
        version="1",
        lifespan=lifespan,
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
    )
    app.add_middleware(RequestContextMiddleware)
    install_auth_error_handlers(app)
    install_error_handlers(app)
    app.include_router(build_health_router(ready))
    app.include_router(
        build_router(auth, release_profile=settings.release_profile.value),
        dependencies=[Depends(request_id_header)],
        responses={
            code: {"description": "Error envelope", "content": {"application/json": {}}}
            for code in COMMON_ERRORS
        },
    )
    app.include_router(build_runs_router(auth, store, hub, reader))
    app.include_router(build_contracts_router(auth, contracts))
    app.include_router(build_connectors_router(auth, connectors))
    app.include_router(build_grants_router(auth, grants))
    app.include_router(build_policies_router(auth, policies, privacy))
    app.include_router(build_profiles_router(auth, profiles, prompts))
    app.include_router(build_run_reads_router(auth, run_reads, artifacts))
    app.include_router(build_artifacts_router(auth, artifacts))
    app.include_router(build_audit_router(auth, audit))
    app.include_router(build_administration_router(auth, administration))
    app.include_router(build_operations_router(auth, ops))
    app.include_router(build_feedback_router(auth, feedback))
    app.include_router(build_approvals_router(auth, approvals))
    app.include_router(build_evaluations_router(auth, evaluations))
    app.include_router(build_activations_router(auth, activations))
    drop_default_validation_responses(app)
    return app


def _check_role(dsn: str) -> None:
    """The API runs as rf_api and nothing broader. An unreachable database is left to /health/ready."""
    try:
        assert_least_privilege_role(dsn, "rf_api")
    except psycopg.OperationalError:
        log.warning("database not reachable at startup: role check skipped, /health/ready reports 503")


class _SafeServerExceptions(logging.Filter):
    """The server may re-log an exception after the API sent a safe error envelope."""

    def filter(self, record: logging.LogRecord) -> bool:
        if record.exc_info and (exception_type := record.exc_info[0]) is not None:
            record.msg = "server exception: %s"
            record.args = (exception_type.__name__,)
        elif isinstance(record.msg, str) and "Traceback (most recent call last):" in record.msg:
            # Starlette sends an already formatted traceback with a failed lifespan event.
            record.msg = "server exception: application lifespan failed"
            record.args = ()
        else:
            return True
        record.exc_info = None
        record.exc_text = None
        record.stack_info = None
        return True


def _server_log_config() -> dict[str, object]:
    from uvicorn.config import LOGGING_CONFIG

    config = deepcopy(LOGGING_CONFIG)
    config["filters"] = {"safe_server_exceptions": {"()": _SafeServerExceptions}}
    config["loggers"]["uvicorn.error"]["filters"] = ["safe_server_exceptions"]
    return config


def main() -> int:
    import uvicorn

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    try:
        settings = ApiSettings.from_env()
        app = create_app(settings, IdentitySettings.from_env())
        _check_role(settings.dsn)
    except (ApiConfigError, IdentityConfigError, ConfigError, OSError, ValueError) as exc:
        sys.stderr.write(f"configuration error: {exc}\n")
        return 2
    log.info("api starting as rf_api on %s:%s", settings.host, settings.port)
    uvicorn.run(
        app, host=settings.host, port=settings.port, access_log=False, proxy_headers=False,
        log_config=_server_log_config(),
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
