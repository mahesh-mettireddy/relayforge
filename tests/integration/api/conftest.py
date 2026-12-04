"""Fixtures of the API integration suite (T11, T20, ci-integration).

Real PostgreSQL with the PRODUCTION Alembic revisions (the database fixtures of the security suite), the real
application from `create_app`, served by a real uvicorn server on a loopback port and called over HTTP.
The only seam is the JWKS source: tokens are signed with a key generated for the session and verified through
a JWKS document, exactly as for a real provider.
RELAYFORGE_TEST_ADMIN_DSN is required. A missing variable is an error, never a skip.
"""

import importlib.util
import socket
import sys
import threading
import time
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
import uvicorn

ROOT = Path(__file__).resolve().parents[3]
SECURITY = ROOT / "tests" / "security"
sys.path.insert(0, str(SECURITY))  # dbseed
sys.path.insert(0, str(ROOT / "tests" / "fixtures"))  # identity_keys

_spec = importlib.util.spec_from_file_location("rf_security_db_fixtures", SECURITY / "conftest.py")
assert _spec is not None and _spec.loader is not None
_mod = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_mod)
env = _mod.env  # the database fixture, re-exported

from api_helpers import ORIGIN, make_world  # noqa: E402
from evaldb import bundle, declaration_for, declared_thresholds  # noqa: E402
from identity_keys import AUDIENCE, ISSUER, KeySet, StaticSource  # noqa: E402

from relayforge.api.stream import StreamSettings  # noqa: E402
from relayforge.entrypoints.api import ApiSettings, create_app  # noqa: E402
from relayforge.infrastructure.db.eval_api_store import EvalSettings  # noqa: E402
from relayforge.infrastructure.identity.config import IdentitySettings  # noqa: E402

STREAM = StreamSettings(
    poll_interval=0.1, heartbeat_seconds=0.4, recheck_seconds=0.6, buffer_events=64, max_per_principal=3,
    max_per_tenant=20,
)


@pytest.fixture(scope="session")
def keys() -> KeySet:
    return KeySet("kid-api")


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


@pytest.fixture(scope="session")
def api(env, keys) -> Iterator[SimpleNamespace]:  # type: ignore[no-untyped-def]
    identity = IdentitySettings(
        issuer=ISSUER, audience=AUDIENCE, jwks_uri="unused", authorization_endpoint=f"{ORIGIN}/dex/auth",
        token_endpoint="unused", redirect_uri=f"{ORIGIN}/auth/callback", client_secret="x" * 16,  # noqa: S106
        signing_key=b"k" * 32, allowed_origins=frozenset({ORIGIN}), session_idle_seconds=600,
        session_absolute_seconds=3600,
    )
    port = _free_port()
    settings = ApiSettings(
        dsn=env.dsn["rf_api"], pool_min=1, pool_max=8, pool_timeout=5.0, stream=STREAM, host="127.0.0.1", port=port
    )
    # The owner's declared thresholds with a current (schema 2) declaration. A dataset registered over HTTP has a
    # content hash of its own, so a test that runs it declares that hash in `declaration` after registering it,
    # exactly as the owner declares a dataset hash before a run. Nothing is waived.
    thresholds = declared_thresholds()
    declaration = declaration_for(thresholds, bundle())
    evaluation = EvalSettings(thresholds, "python-test", "api-test", declaration)
    app = create_app(settings, identity, jwks_source=StaticSource(keys), eval_settings=evaluation)
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning", lifespan="on"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.time() + 20
    while not server.started and time.time() < deadline:
        time.sleep(0.05)
    assert server.started, "the API server did not start"
    yield SimpleNamespace(base=f"http://127.0.0.1:{port}", identity=identity, app=app, declaration=declaration)
    server.should_exit = True
    thread.join(timeout=20)


@pytest.fixture()
def http(api) -> Iterator[httpx.Client]:  # type: ignore[no-untyped-def]
    with httpx.Client(base_url=api.base, timeout=20.0) as client:
        yield client


@pytest.fixture()
def world(env, keys):  # type: ignore[no-untyped-def]
    """A new synthetic tenant with one principal holding every run permission, and a bearer token for it."""
    return make_world(env, keys)
