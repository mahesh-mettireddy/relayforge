"""Fail-closed errors (ADR-06, SEC-35). Callers must not forward the input when one of these is raised."""

from __future__ import annotations


class PrivacyFilterError(RuntimeError):
    """The filter cannot guarantee a result. There is no unfiltered fallback."""


class ModelAbsentError(PrivacyFilterError):
    """The configured spaCy model package is not installed. It is never downloaded at runtime (ADR-18)."""
