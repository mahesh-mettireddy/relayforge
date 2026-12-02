"""Typed port and domain errors (API_CONTRACTS section 9.4). The API layer maps them to ERR codes."""

from __future__ import annotations


class DomainError(Exception):
    """Base class. `err_code` is the API_CONTRACTS ERR code."""

    err_code = "INTERNAL"


class NotFound(DomainError):
    err_code = "NOT_FOUND"


class TenantMismatch(NotFound):
    """Cross-tenant access is reported as NOT_FOUND, never as a distinct error."""


class RevisionConflict(DomainError):
    err_code = "REVISION_CONFLICT"


class StateConflict(DomainError):
    err_code = "STATE_CONFLICT"


class InvalidTransition(StateConflict):
    """No row of the transition table matches (STM-G-01, STM-X-*)."""


class RunTerminal(StateConflict):
    err_code = "RUN_TERMINAL"


class PolicyDenied(DomainError):
    err_code = "POLICY_DENIED"


class PrivacyBlocked(DomainError):
    err_code = "PRIVACY_BLOCKED"


class CapabilityNotAllowed(DomainError):
    err_code = "CAPABILITY_NOT_ALLOWED"


class ModeForbidsWrite(DomainError):
    err_code = "MODE_FORBIDS_WRITE"


class ApprovalStale(DomainError):
    err_code = "APPROVAL_STALE"


class ApprovalExpired(DomainError):
    err_code = "APPROVAL_EXPIRED"


class ApprovalNotPending(DomainError):
    err_code = "APPROVAL_NOT_PENDING"


class ActivationStale(DomainError):
    err_code = "ACTIVATION_STALE"


class ActivationRequired(DomainError):
    err_code = "ACTIVATION_REQUIRED"


class EvidenceIncomplete(DomainError):
    err_code = "EVIDENCE_INCOMPLETE"


class BudgetExhausted(DomainError):
    err_code = "BUDGET_EXHAUSTED"


class QuotaExceeded(DomainError):
    err_code = "QUOTA_EXCEEDED"


class ModelUnsupported(DomainError):
    err_code = "MODEL_UNSUPPORTED"


class ModelUnavailable(DomainError):
    err_code = "MODEL_UNAVAILABLE"


class ModelOutputInvalid(DomainError):
    err_code = "MODEL_OUTPUT_INVALID"


class ModelTimeout(DomainError):
    err_code = "MODEL_TIMEOUT"


class ContextBudgetExceeded(DomainError):
    err_code = "CONTEXT_BUDGET_EXCEEDED"


class ConnectorUnavailable(DomainError):
    err_code = "CONNECTOR_UNAVAILABLE"


class ConnectorNotValidated(DomainError):
    err_code = "CONNECTOR_NOT_VALIDATED"


class CapabilityVersionMismatch(DomainError):
    err_code = "CAPABILITY_VERSION_MISMATCH"


class OutcomeUnknown(DomainError):
    err_code = "OUTCOME_UNKNOWN"


class ResourceConflict(DomainError):
    err_code = "RESOURCE_CONFLICT"


class AuditUnavailable(DomainError):
    """Blocks a consequential write (PORT-25, INV-19)."""

    err_code = "AUDIT_UNAVAILABLE"


class SelfApproval(PolicyDenied):
    """The maker of an action cannot approve it (STM-P-02, STM-X-14)."""
