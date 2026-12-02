"""Secret port (TASK-22). Connector configuration holds a secret reference, never a value.

The implementation lives in `infrastructure.credentials` and runs in the worker only (INV-14, SEC-83).
"""

from __future__ import annotations

from typing import Protocol


class SecretError(RuntimeError):
    """Never carries a secret value or a file path outside the configured root."""


class Secret:
    """A secret value that does not leak through repr, str, format, logs or pickling."""

    __slots__ = ("_value",)

    def __init__(self, value: str) -> None:
        self._value = value

    def reveal(self) -> str:
        return self._value

    def __repr__(self) -> str:
        return "Secret(<redacted>)"

    __str__ = __repr__

    def __format__(self, spec: str) -> str:
        return "Secret(<redacted>)"

    def __reduce__(self) -> tuple[()]:
        raise TypeError("a Secret is not serializable")


class SecretResolver(Protocol):
    def resolve(self, ref: str) -> Secret: ...
