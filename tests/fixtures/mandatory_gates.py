"""A threshold document that carries every mandatory gate at its code bound, and the external measurements
that satisfy the gates the executor does not measure itself (B3-01). Test helper only."""

from __future__ import annotations

from typing import Any

from relayforge.application.evaluation.verdict import BUILTIN_METRICS, MANDATORY_GATES

EXTERNAL_GATES = tuple(n for n in MANDATORY_GATES if n not in BUILTIN_METRICS)


def thresholds(categories: list[str], **extra: Any) -> dict[str, Any]:
    metrics: dict[str, Any] = {
        name: {"comparator": comparator, "value": value, "required": True}
        for name, (comparator, value) in MANDATORY_GATES.items()
    }
    metrics.update(extra)
    return {"required_categories": categories, "metrics": metrics}


def external(**overrides: Any) -> dict[str, dict[str, Any]]:
    """Measurements that satisfy every external mandatory gate. A test names the one it wants to break."""
    out: dict[str, dict[str, Any]] = {}
    for name in EXTERNAL_GATES:
        comparator, bound = MANDATORY_GATES[name]
        if comparator == "gte_ratio":
            out[name] = {"numerator": 3, "denominator": 3, "value": 3, "source_ref": "unit-test"}
        else:
            out[name] = {"value": bound, "source_ref": "unit-test"}
    out.update(overrides)
    return out
