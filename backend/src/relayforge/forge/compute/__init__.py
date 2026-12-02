"""Built-in deterministic compute.* capability family (ADR-21)."""

from relayforge.forge.compute.adapter import (
    CAPABILITY_KEY,
    DESTINATION,
    MatchRecordsAdapter,
    match_records_descriptor,
)
from relayforge.forge.compute.match import Category, MatchInputError, MatchSpec, match_records

__all__ = [
    "CAPABILITY_KEY", "DESTINATION", "Category", "MatchInputError", "MatchRecordsAdapter", "MatchSpec",
    "match_records", "match_records_descriptor",
]
