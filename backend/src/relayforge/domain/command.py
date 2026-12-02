"""Command delivery state machine (LLD section 7, STM-D) and command preconditions (OBX-I-05)."""

from __future__ import annotations

from dataclasses import dataclass, replace
from enum import StrEnum

from relayforge.domain.errors import StateConflict
from relayforge.domain.ids import CommandId, RunId, TenantContext, TenantId
from relayforge.domain.run import NONTERMINAL, RunStatus
from relayforge.domain.statemachine import TransitionTable, rule


class CommandType(StrEnum):
    PAUSE = "PAUSE"
    RESUME = "RESUME"
    CANCEL = "CANCEL"
    CLARIFY = "CLARIFY"
    REVISE_GOAL = "REVISE_GOAL"
    REPLAN = "REPLAN"
    REVOKE_CAPABILITY = "REVOKE_CAPABILITY"
    ADJUST_BUDGET = "ADJUST_BUDGET"


# CAS on expected_control_revision is optional for these dominating, idempotent commands (A2-05).
CAS_OPTIONAL = frozenset({CommandType.PAUSE, CommandType.CANCEL, CommandType.REVOKE_CAPABILITY})


class CommandState(StrEnum):
    PERSISTED = "PERSISTED"
    DELIVERED = "DELIVERED"
    APPLIED = "APPLIED"
    REJECTED = "REJECTED"


class CommandEvent(StrEnum):
    RELAY_ACKNOWLEDGED = "relay_acknowledged"
    APPLIED = "applied"
    REJECTED = "rejected"


C = CommandState
CE = CommandEvent

COMMAND_TABLE: TransitionTable[CommandState, CommandEvent] = TransitionTable(
    "command",
    [
        rule("STM-D-02", [C.PERSISTED], CE.RELAY_ACKNOWLEDGED, [C.DELIVERED]),
        rule("STM-D-03", [C.PERSISTED, C.DELIVERED], CE.APPLIED, [C.APPLIED]),
        rule("STM-D-04", [C.PERSISTED, C.DELIVERED], CE.REJECTED, [C.REJECTED]),
    ],
    [C.APPLIED, C.REJECTED],
)

_VALID_FROM: dict[CommandType, frozenset[RunStatus]] = {
    CommandType.PAUSE: NONTERMINAL - {RunStatus.CANCEL_REQUESTED, RunStatus.PAUSING, RunStatus.PAUSED},
    CommandType.RESUME: frozenset({RunStatus.PAUSED, RunStatus.NEEDS_RECONCILIATION}),
    CommandType.CANCEL: NONTERMINAL,
    CommandType.CLARIFY: NONTERMINAL,
    CommandType.REVISE_GOAL: NONTERMINAL,
    CommandType.REPLAN: frozenset(
        {
            RunStatus.PLANNING,
            RunStatus.VALIDATING,
            RunStatus.AWAITING_APPROVAL,
            RunStatus.PAUSED,
            RunStatus.RETRY_WAIT,
        }
    ),
    CommandType.REVOKE_CAPABILITY: NONTERMINAL,
    CommandType.ADJUST_BUDGET: NONTERMINAL,
}


def rejection_reason(
    command: CommandType, run_status: RunStatus, *, pause_requested: bool = False
) -> str | None:
    """Reason code when the command is REJECTED for this run status, else None (OBX-I-05 d, OBX-I-07)."""
    if run_status not in NONTERMINAL:
        return "RUN_TERMINAL"
    if command is CommandType.PAUSE and run_status is RunStatus.CANCEL_REQUESTED:
        return "CANCEL_IN_PROGRESS"
    if command is CommandType.RESUME and run_status is RunStatus.NEEDS_RECONCILIATION and not pause_requested:
        return "NOT_PAUSED"
    if run_status not in _VALID_FROM[command]:
        if command in (CommandType.PAUSE,) and run_status in (RunStatus.PAUSING, RunStatus.PAUSED):
            return None  # idempotent no-op, applied with no_change
        return "INVALID_FOR_STATUS"
    return None


@dataclass(frozen=True)
class Command:
    id: CommandId
    tenant_id: TenantId
    run_id: RunId
    command_type: CommandType
    command_seq: int
    state: CommandState = CommandState.PERSISTED
    reason_code: str | None = None

    def __post_init__(self) -> None:
        if self.command_seq < 1:
            raise ValueError("command_seq starts at 1")

    def apply_event(
        self, ctx: TenantContext, event: CommandEvent, *, reason_code: str | None = None
    ) -> Command:
        ctx.require_tenant(self.tenant_id)
        row = COMMAND_TABLE.resolve(self.state, event)
        if event is CommandEvent.REJECTED and not reason_code:
            raise ValueError("a rejection needs a reason code")
        return replace(self, state=next(iter(row.targets)), reason_code=reason_code or self.reason_code)


def next_applicable(applied_command_seq: int, pending: list[Command]) -> Command | None:
    """Commands apply in `command_seq` order with no gaps (OBX-I-05)."""
    for c in pending:
        if c.command_seq == applied_command_seq + 1:
            return c
    return None


def advance_applied_seq(applied_command_seq: int, command_seq: int) -> int:
    """The applied sequence moves forward by exactly one (STM-X-13)."""
    if command_seq != applied_command_seq + 1:
        raise StateConflict("applied sequence moves forward by one")
    return command_seq
