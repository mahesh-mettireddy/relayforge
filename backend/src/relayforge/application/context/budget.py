"""Token budget allocation and rebalancing (CONTEXT_ENGINE section 5, 5.1, 5.2, 5.3). Pure functions."""

from __future__ import annotations

from dataclasses import dataclass

from relayforge.domain.errors import ContextBudgetExceeded

SAFETY_MARGIN_PERCENT = 5  # proposal, to be adjusted from measured estimator error (section 5.1)
BUCKETS = ("instructions", "task_state", "schemas", "evidence", "history", "output")

# (instructions, task_state, schemas, evidence, history, output) per section 5.3. Proposals, not measured.
_TIERS: tuple[tuple[int, tuple[int, int, int, int, int, int]], ...] = (
    (4_096, (768, 768, 512, 1_024, 256, 768)),
    (8_192, (1_024, 1_024, 1_024, 2_048, 1_024, 2_048)),
    (16_384, (1_024, 1_536, 1_536, 6_144, 2_048, 4_096)),
    (32_768, (1_024, 2_048, 2_048, 14_336, 4_096, 9_216)),
)


class ContextBudgetError(ContextBudgetExceeded):
    """Mandatory content does not fit. `items` lists `(id, estimated_tokens)` so the harness can decompose."""

    def __init__(self, message: str, items: tuple[tuple[str, int], ...] = ()) -> None:
        super().__init__(message)
        self.items = items


@dataclass(frozen=True)
class Demand:
    """Estimated tokens each bucket would use if nothing were cut."""

    instructions: int
    task_state: int
    schemas: int
    evidence: int
    history: int


@dataclass(frozen=True)
class Allocation:
    context_limit: int
    output_reserve: int
    safety_margin: int
    working_input_limit: int
    defaults: dict[str, int]
    granted: dict[str, int]

    def ledger(self) -> dict[str, object]:
        return {
            "context_limit": self.context_limit,
            "output_reserve": self.output_reserve,
            "safety_margin": self.safety_margin,
            "working_input_limit": self.working_input_limit,
            "default_allocation": dict(self.defaults),
            "granted": dict(self.granted),
        }


def default_allocation(context_limit: int) -> dict[str, int]:
    chosen = None
    for size, row in _TIERS:
        if context_limit >= size:
            chosen = (size, row)
    if chosen is None:
        raise ContextBudgetError(
            f"context limit {context_limit} is below the smallest supported profile (4096)"
        )
    size, row = chosen
    out = dict(zip(BUCKETS, row, strict=True))
    out["evidence"] += context_limit - size  # a larger window than the table tops out goes to evidence
    return out


def allocate(
    context_limit: int,
    profile_max_output: int,
    demand: Demand,
    mandatory_ids: tuple[tuple[str, int], ...] = (),
) -> Allocation:
    """Apply rebalancing rules 1 to 6. Mandatory content is never reduced: if it does not fit, raise."""
    defaults = default_allocation(context_limit)
    output_reserve = min(defaults["output"], profile_max_output)  # never above what the profile can emit
    margin = context_limit * SAFETY_MARGIN_PERCENT // 100
    working = context_limit - output_reserve - margin
    mandatory = demand.instructions + demand.task_state
    if mandatory + demand.schemas > working:
        raise ContextBudgetError(
            f"mandatory context needs {mandatory + demand.schemas} tokens, "
            f"the working input limit is {working}",
            mandatory_ids,
        )
    remaining = working - mandatory - demand.schemas
    evidence = min(demand.evidence, remaining)  # unused tokens of every bucket flow to evidence first
    history = min(demand.history, remaining - evidence)  # then history, which shrinks first when short
    granted = {
        "instructions": demand.instructions,
        "task_state": demand.task_state,
        "schemas": demand.schemas,
        "evidence": evidence,
        "history": history,
        "output": output_reserve,
    }
    return Allocation(context_limit, output_reserve, margin, working, defaults, granted)
