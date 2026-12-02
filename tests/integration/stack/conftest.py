"""Fixtures of the Compose stack suite (ci-integration).

The suite needs the running stack: COMPOSE_FILE and COMPOSE_PROFILES=app,demo in the environment and the
services started by scripts/ci/compose_up.py. When the stack is absent the tests FAIL if ci-integration set
RF_REQUIRE (has_compose or has_integration), and skip only on a developer machine without Docker.
"""

import pytest
from stackutil import ps, required


def _absent(reason: str) -> None:
    if required():
        pytest.fail(f"the stack is required (RF_REQUIRE) but unavailable: {reason}")
    pytest.skip(reason)


@pytest.fixture(scope="session")
def services() -> dict[str, list[dict]]:
    try:
        rows = ps()
    except Exception as e:  # noqa: BLE001 (docker missing, daemon down, compose error)
        _absent(f"docker compose ps failed: {type(e).__name__}")
    if not rows:
        _absent("docker compose reports no containers")
    out: dict[str, list[dict]] = {}
    for row in rows:
        out.setdefault(row["Service"], []).append(row)
    return out
