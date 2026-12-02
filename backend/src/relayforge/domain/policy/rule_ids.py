"""Stable rule IDs emitted by the built-in structural checks. Recorded in audit (SEC-19, STM-R-08)."""

from __future__ import annotations

from enum import StrEnum


class RuleId(StrEnum):
    DEFAULT_DENY = "POL-SYS-000"
    NO_IDENTITY = "POL-SYS-001"
    TENANT_MISMATCH = "POL-SYS-002"
    UNKNOWN_DATA_CLASS = "POL-SYS-003"
    NO_GRANT = "POL-SYS-004"
    MODE_FORBIDS_WRITE = "POL-SYS-005"
