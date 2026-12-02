"""Forge errors. Messages never contain credentials, row data or raw upstream bodies."""

from __future__ import annotations


class ForgeError(Exception):
    code = "FORGE_ERROR"


class Rejected(ForgeError):
    """The call is refused before or while talking to the source (validation, allowlist, limits)."""

    code = "REJECTED"


class PolicyDenied(ForgeError):
    code = "POLICY_DENIED"

    def __init__(self, rule_ids: tuple[str, ...]) -> None:
        super().__init__("policy denied the read: " + ",".join(rule_ids))
        self.rule_ids = rule_ids


class PrivacyBlocked(ForgeError):
    code = "PRIVACY_BLOCKED"


class UpstreamError(ForgeError):
    """The source failed or answered something unacceptable. Retry decisions belong to the caller."""

    code = "UPSTREAM_ERROR"

    def __init__(self, message: str, *, code: str = "UPSTREAM_ERROR") -> None:
        super().__init__(message)
        self.code = code
