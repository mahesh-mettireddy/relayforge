"""Attribute allowlists (OBS-04, OBS-10, OBS-11, ADR-08): nothing outside the lists leaves the process."""
from relayforge.infrastructure.telemetry import (
    ALLOWED_METRIC_LABELS,
    ALLOWED_SPAN_ATTRIBUTES,
    sanitize_attributes,
)

RUN = "0f6c1c1e-6a39-4a4e-9a52-2d3c1a7a9a10"


def test_allowlisted_identifiers_and_numbers_are_kept() -> None:
    attrs = {
        "relayforge.run_id": RUN, "relayforge.plan_revision": 3, "relayforge.outcome": "PROPOSAL_FINISH",
        "relayforge.duration_ms": 12.5, "http.route": "/v1/runs/{run_id}", "http.response.status_code": 200,
    }
    assert sanitize_attributes(attrs) == attrs


def test_unlisted_keys_are_dropped() -> None:
    out = sanitize_attributes({"relayforge.run_id": RUN, "user.email": "a@b.example", "prompt": "x",
                               "http.url": "https://h/v1/runs?token=s", "exception.message": "boom"})
    assert out == {"relayforge.run_id": RUN}


def test_free_text_under_an_allowed_key_is_dropped() -> None:
    bad = ["synthetic goal: pay Alice", "alice@example.com", "https://h/x?token=abc", "a=b", "", "x" * 200,
           "line\nbreak", ["a", "b"], None, b"bytes"]
    for value in bad:
        assert sanitize_attributes({"relayforge.outcome": value}) == {}, value


def test_metric_labels_are_bounded_and_carry_no_identity() -> None:
    forbidden = {"tenant_id", "run_id", "action_id", "attempt_id", "user_id", "trace_id", "prompt", "error_message",
                 "relayforge.run_id", "relayforge.tenant_ref"}
    assert not (ALLOWED_METRIC_LABELS & forbidden)
    assert ALLOWED_METRIC_LABELS <= {"status", "capability_id", "outcome_class", "adapter_id", "model_profile_id",
                                     "error_code", "http.request.method", "http.response.status_code", "http.route"}


def test_span_allowlist_has_no_content_keys() -> None:
    for key in ALLOWED_SPAN_ATTRIBUTES:
        parts = set(key.replace(".", "_").split("_"))
        assert not parts & {"prompt", "message", "content", "reasoning", "email", "token", "url", "body"}
