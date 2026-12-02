"""Table-driven transition engine shared by every state machine (STM-G-01).

A machine is a set of rows (rule id, source states, event, target states). Statuses are never
assigned outside `TransitionTable.resolve`. A row with several targets needs the caller to name
the target, so the choice is explicit and checked.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from enum import StrEnum
from typing import Generic, TypeVar

from relayforge.domain.errors import InvalidTransition, StateConflict

S = TypeVar("S", bound=StrEnum)
E = TypeVar("E", bound=StrEnum)


@dataclass(frozen=True)
class Rule(Generic[S, E]):
    rule_id: str
    sources: frozenset[S]
    event: E
    targets: frozenset[S]


def rule(rule_id: str, sources: Iterable[S], event: E, targets: Iterable[S]) -> Rule[S, E]:
    return Rule(rule_id, frozenset(sources), event, frozenset(targets))


class TransitionTable(Generic[S, E]):
    def __init__(
        self,
        name: str,
        rules: Iterable[Rule[S, E]],
        terminal: Iterable[S],
        terminal_error: type[StateConflict] = StateConflict,
    ) -> None:
        self.name = name
        self.rules = tuple(rules)
        self.terminal = frozenset(terminal)
        self._terminal_error = terminal_error
        for r in self.rules:
            if r.sources & self.terminal:
                raise ValueError(f"{name}: rule {r.rule_id} leaves a terminal status (STM-X)")

    def candidates(self, current: S, event: E) -> list[Rule[S, E]]:
        return [r for r in self.rules if current in r.sources and r.event == event]

    def resolve(self, current: S, event: E, to: S | None = None) -> Rule[S, E]:
        """Return the matching row, or raise. Terminal statuses have no outgoing rows."""
        if current in self.terminal:
            raise self._terminal_error(f"{self.name}: {current} is terminal, event {event} refused")
        rows = self.candidates(current, event)
        if not rows:
            raise InvalidTransition(f"{self.name}: no transition from {current} on {event}")
        targets = frozenset().union(*(r.targets for r in rows))
        if to is None:
            if len(targets) != 1:
                raise InvalidTransition(f"{self.name}: event {event} from {current} needs an explicit target")
            to = next(iter(targets))
        matching = [r for r in rows if to in r.targets]
        if not matching:
            raise InvalidTransition(f"{self.name}: {current} -> {to} is not allowed on {event}")
        return matching[0]

    def allowed(self, current: S) -> frozenset[tuple[E, S]]:
        return frozenset((r.event, t) for r in self.rules if current in r.sources for t in r.targets)

    def edges(self) -> frozenset[tuple[S, S]]:
        return frozenset((s, t) for r in self.rules for s in r.sources for t in r.targets)
