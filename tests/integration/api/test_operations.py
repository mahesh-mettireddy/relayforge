"""API-093, API-003: the operations summary and the health detail.

Only measured values appear, over the stated window, and a value that cannot be measured is null with state
UNKNOWN, never zero. Nothing from another workspace is counted.
"""

import uuid
from datetime import UTC, datetime, timedelta

from api_helpers import admin, err, example, make_world, schema_check
from dbseed import h

PERMS = ("ops:read", "ops:health_detail")


def world(env, keys, perms=PERMS):  # type: ignore[no-untyped-def]
    return make_world(env, keys, perms=perms, label="o")


def metrics(body):  # type: ignore[no-untyped-def]
    return {m["name"]: m for m in body["metrics"]}


def add_call(env, w, *, tokens=None, latency=None, outcome="PROPOSAL", at=None):  # type: ignore[no-untyped-def]
    known = tokens is not None
    admin(env, "INSERT INTO model_calls (tenant_id, id, run_id, model_profile_id, envelope_hash, dependency_vector_hash,"
          " outcome, input_tokens, input_tokens_state, output_tokens, output_tokens_state, cost_state, reserved_tokens,"
          " latency_ms, started_at) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,'UNKNOWN',100,%s,%s)",
          (w.tenant, uuid.uuid4(), w.seed.run, w.seed.profile, h(), h(), outcome, tokens, "ACTUAL" if known else "UNKNOWN",
           tokens and tokens // 2, "ACTUAL" if known else "UNKNOWN", latency, at or datetime.now(UTC)))


def test_the_summary_reports_measured_values_and_marks_the_rest_unknown(http, env, keys) -> None:  # type: ignore[no-untyped-def]
    w = world(env, keys)
    r = http.get("/v1/operations", headers=w.headers)
    assert r.status_code == 200, r.text
    first = r.json()
    schema_check("Operations", first)
    assert first["window"] == "24h" and first["sample_count"] == {"value": 1, "state": "ACTUAL"}  # the seed run
    m = metrics(first)
    assert m["runs_created"]["value"] == "1" and m["runs_created"]["state"] == "MEASURED"
    assert m["model_calls"]["value"] == "1" and m["model_calls_usage_unknown"]["value"] == "1"
    # the seed call reported no tokens and no latency: those are unknown, not zero
    for name in ("model_input_tokens_reported", "model_output_tokens_reported", "model_latency_p50", "model_latency_p95",
                 "run_failure_ratio"):
        assert m[name]["value"] is None and m[name]["state"] == "UNKNOWN", name
    assert m["approvals_pending"]["value"] == "1" and m["actions_outcome_unknown"]["value"] == "0"
    assert {q["name"]: q["depth"] for q in first["queues"]} == {"outbox": {"value": None, "state": "UNKNOWN"},
                                                                 "reconcile_queue": {"value": None, "state": "UNKNOWN"}}
    assert first["connectors"] == [{"connector_revision_id": str(w.seed.connector_rev), "health_state": "healthy",
                                    "circuit_state": "CLOSED"}]
    assert first["recovery_status"] == {"state": "OK", "pending_reconciliations": {"value": 1, "state": "ACTUAL"}}  # the seed request
    assert first["freshness"]["max_age_seconds"] == 0
    # real figures appear as soon as they exist
    add_call(env, w, tokens=1000, latency=800)
    add_call(env, w, tokens=3000, latency=1200, outcome="FAILED")
    admin(env, "UPDATE runs SET status = 'FAILED', terminal_at = now() WHERE id = %s", (w.seed.run,))
    body = http.get("/v1/operations", params={"window": "1h"}, headers=w.headers).json()
    schema_check("Operations", body)
    example("api_093_operations", body)
    m = metrics(body)
    assert body["window"] == "1h" and m["model_calls"]["value"] == "3" and m["model_calls_failed"]["value"] == "1"
    assert m["model_input_tokens_reported"]["value"] == "4000" and m["model_output_tokens_reported"]["value"] == "2000"
    assert m["model_latency_p50"]["value"] == "1000" and m["model_latency_p95"]["value"] == "1180"
    assert m["runs_failed"]["value"] == "1" and m["runs_completed"]["value"] == "0" and m["run_failure_ratio"]["value"] == "1"
    admin(env, "UPDATE action_proposals SET status = 'OUTCOME_UNKNOWN' WHERE id = %s", (w.seed.action,))
    again = http.get("/v1/operations", headers=w.headers).json()
    assert metrics(again)["actions_outcome_unknown"]["value"] == "1"
    assert again["recovery_status"]["pending_reconciliations"]["value"] == 2  # the unknown action and the seed request


def test_the_window_bounds_the_sample_and_is_validated(http, env, keys) -> None:  # type: ignore[no-untyped-def]
    w = world(env, keys)
    old = datetime.now(UTC) - timedelta(days=3)
    add_call(env, w, tokens=500, latency=100, at=old)
    admin(env, "UPDATE runs SET created_at = %s WHERE id = %s", (old, w.seed.run))
    day = metrics(http.get("/v1/operations", params={"window": "24h"}, headers=w.headers).json())
    assert day["runs_created"]["value"] == "0" and day["model_calls"]["value"] == "1"  # only the seed call is recent
    week = http.get("/v1/operations", params={"window": "7d"}, headers=w.headers).json()
    assert metrics(week)["runs_created"]["value"] == "1" and metrics(week)["model_calls"]["value"] == "2"
    assert week["sample_count"] == {"value": 1, "state": "ACTUAL"}
    for bad in ("45d", "0m", "30s", "abc", "99999d", "1w", "-5h"):
        err(http.get("/v1/operations", params={"window": bad}, headers=w.headers), 422, "VALIDATION_FAILED")


def test_the_summary_is_isolated_and_default_deny(http, env, keys) -> None:  # type: ignore[no-untyped-def]
    a, b = world(env, keys), world(env, keys)
    for _ in range(4):
        add_call(env, a, tokens=10, latency=10)
    assert metrics(http.get("/v1/operations", headers=a.headers).json())["model_calls"]["value"] == "5"
    assert metrics(http.get("/v1/operations", headers=b.headers).json())["model_calls"]["value"] == "1"
    err(http.get("/v1/operations", headers=world(env, keys, perms=("run:read",)).headers), 403, "FORBIDDEN")
    err(http.get("/v1/operations", headers=world(env, keys, perms=("ops:health_detail",)).headers), 403, "FORBIDDEN")
    err(http.get("/v1/operations"), 401, "AUTH_REQUIRED")


def test_the_health_detail_reports_what_the_api_can_probe(http, env, keys) -> None:  # type: ignore[no-untyped-def]
    w = world(env, keys)
    r = http.get("/health/detail", headers=w.headers)
    assert r.status_code == 200, r.text
    body = r.json()
    schema_check("HealthDetail", body)
    example("api_003_health_detail", body)
    states = {c["name"]: c["state"] for c in body["components"]}
    assert states == {"database": "healthy", "schema": "healthy", "connectors": "healthy", "recovery_mode": "healthy",
                      "workflow_engine": "unknown", "model_gateway": "unknown", "outbox_relay": "unknown"}
    assert "host" not in r.text.lower() and "dsn" not in r.text.lower() and "password" not in r.text.lower()
    admin(env, "UPDATE connector_health SET health_state = 'degraded' WHERE connector_revision_id = %s", (w.seed.connector_rev,))
    assert {c["name"]: c["state"] for c in http.get("/health/detail", headers=w.headers).json()["components"]}[
        "connectors"] == "degraded"
    assert admin(env, "SELECT count(*) FROM audit_events WHERE tenant_id = %s AND event_type = 'ops.health_detail_read'",
                 (w.tenant,)) == [(2,)]
    err(http.get("/health/detail", headers=world(env, keys, perms=("ops:read",)).headers), 403, "FORBIDDEN")
    err(http.get("/health/detail"), 401, "AUTH_REQUIRED")
    assert http.get("/health/live").json() == {"status": "ok"}  # the public probes stay open and detail free
