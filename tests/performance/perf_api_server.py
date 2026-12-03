"""The real API application in its own process, so the load generator (the test process) is separate from the
system under test (SRD NFR-01 measurement method). Test code only.

Production settings come from the environment exactly as in a deployment (`ApiSettings.from_env`: pool sizes,
SSE limits). The only seam is the JWKS source: tokens are signed with a key generated for the session and the public
key set is read from RF_PERF_JWKS_FILE, as the integration suite does.
"""
import json
import os
from pathlib import Path
from typing import Any

import uvicorn

from relayforge.entrypoints.api import ApiSettings, create_app
from relayforge.infrastructure.identity.config import IdentitySettings

ORIGIN = "https://app.test"


class FileJwks:
    def __init__(self, path: Path) -> None:
        self.doc = json.loads(path.read_text(encoding="utf-8"))

    def fetch(self) -> dict[str, Any]:
        return self.doc  # type: ignore[no-any-return]


def main() -> None:
    settings = ApiSettings.from_env()
    identity = IdentitySettings(
        issuer=os.environ["RF_PERF_ISSUER"], audience=os.environ["RF_PERF_AUDIENCE"], jwks_uri="unused",
        authorization_endpoint=f"{ORIGIN}/dex/auth", redirect_uri=f"{ORIGIN}/auth/callback",
        token_endpoint="unused",  # noqa: S106 - an endpoint name, not a secret
        client_secret=os.urandom(16).hex(), signing_key=os.urandom(32), allowed_origins=frozenset({ORIGIN}),
        session_idle_seconds=600, session_absolute_seconds=3600,
    )
    app = create_app(settings, identity, jwks_source=FileJwks(Path(os.environ["RF_PERF_JWKS_FILE"])))
    uvicorn.run(app, host="127.0.0.1", port=settings.port, log_level="warning", lifespan="on")


main()
