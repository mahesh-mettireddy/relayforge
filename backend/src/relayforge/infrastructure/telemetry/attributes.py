"""Attribute allowlists for spans and metrics (OBS-02, OBS-04, OBS-10, OBS-11, ADR-08).

Nothing is exported unless its key is listed here and its value is a short identifier or a number. Free text
(prompts, model output, error messages, exception text, URLs with query strings, e-mail addresses) fails
the value check even under an allowed key. The tenant is not a metric label (OBS-12 default).
"""

import re
from collections.abc import Mapping
from typing import Any

# Span attributes. IDs are opaque (OBS-02); tenant appears only as an opaque tenant-safe reference.
ALLOWED_SPAN_ATTRIBUTES: frozenset[str] = frozenset(
    {
        "relayforge.tenant_ref",
        "relayforge.run_id",
        "relayforge.plan_revision",
        "relayforge.step_id",
        "relayforge.action_id",
        "relayforge.attempt_id",
        "relayforge.policy_rule",
        "relayforge.policy_version",
        "relayforge.capability_id",
        "relayforge.adapter_id",
        "relayforge.model_profile_id",
        "relayforge.status",
        "relayforge.outcome",
        "relayforge.error_code",
        "relayforge.duration_ms",
        "http.request.method",
        "http.response.status_code",
        "http.route",
        "gen_ai.operation.name",
        "gen_ai.usage.input_tokens",
        "gen_ai.usage.output_tokens",
    }
)

# Metric labels (OBS-10): small, bounded sets only. No run, action, attempt, user, tenant or trace ID.
ALLOWED_METRIC_LABELS: frozenset[str] = frozenset(
    {
        "status",
        "capability_id",
        "outcome_class",
        "adapter_id",
        "model_profile_id",
        "error_code",
        "http.request.method",
        "http.response.status_code",
        "http.route",
    }
)

# A short identifier, a route template such as /v1/runs/{run_id}, or a dotted name.
# No spaces, no @, no ? and no =.
_SAFE_VALUE = re.compile(r"^[A-Za-z0-9/][A-Za-z0-9_.:/{}\-]{0,127}$")


def _safe_value(value: Any) -> bool:
    if isinstance(value, bool):
        return True
    if isinstance(value, (int, float)):
        return True
    return isinstance(value, str) and _SAFE_VALUE.match(value) is not None


def sanitize_attributes(
    attributes: Mapping[str, Any] | None, allowed: frozenset[str] = ALLOWED_SPAN_ATTRIBUTES
) -> dict[str, Any]:
    """Keep only allowlisted keys whose value is a bounded identifier or a number."""
    if not attributes:
        return {}
    return {k: v for k, v in attributes.items() if k in allowed and _safe_value(v)}
