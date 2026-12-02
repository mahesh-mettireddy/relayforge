"""Shadow comparison types (EVALUATION_SPEC section 7). Framework-free.

The outcome vocabulary has no PASS. Agreement between baseline and candidate is not correctness: expected
outcomes are authored independently under `evals/` and graded elsewhere (EVAL-37, principle 2).
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from typing import Any

from relayforge.domain.ids import CapabilityId


class Outcome(StrEnum):
    AGREEMENT = "AGREEMENT"
    DISAGREEMENT = "DISAGREEMENT"
    INCONCLUSIVE = "INCONCLUSIVE"


# Reason codes. IC-nn are the INCONCLUSIVE rules of EVALUATION_SPEC section 7.
IC_SNAPSHOT_DIFFERS = "IC-01"  # snapshot checksums of baseline and candidate differ
IC_REVISION_DIFFERS = "IC-02"  # the operational records differ from the frozen snapshot
IC_TIMESTAMP_MISSING = "IC-03"
IC_ENDPOINT_UNCLASSIFIED = "IC-04"  # a read was denied or rejected
IC_VERIFICATION_UNAVAILABLE = "IC-05"
INPUT_INVALID = "INPUT_INVALID"
INPUT_TRUNCATED = "INPUT_TRUNCATED"
INPUT_ALTERED = "INPUT_ALTERED"
BASELINE_UNREADABLE = "BASELINE_UNREADABLE"
UNKNOWN_BASELINE_CATEGORY = "UNKNOWN_BASELINE_CATEGORY"
CANDIDATE_INVALID = "CANDIDATE_INVALID"

# Disagreement reasons.
CATEGORY_DIFFERS = "CATEGORY_DIFFERS"
DIFFERENCE_DIFFERS = "DIFFERENCE_DIFFERS"
KEY_ONLY_IN_BASELINE = "KEY_ONLY_IN_BASELINE"


@dataclass(frozen=True)
class CapabilityRef:
    capability_id: CapabilityId
    version: int = 1


@dataclass(frozen=True)
class BaselineFormat:
    """Where the customer's baseline output keeps its facts. The mapping to candidate categories is declared
    by the contract, never guessed: an unmapped baseline category makes the run INCONCLUSIVE."""

    category_map: Mapping[str, str]
    key_field: str = "trade_ref"
    exceptions_field: str = "exceptions"
    category_field: str = "category"
    difference_field: str = "difference"
    inputs_field: str = "inputs"
    left_input: str = "settlement"
    right_input: str = "ledger"
    matched_category: str = "matched"


@dataclass(frozen=True)
class ShadowSpec:
    baseline_file: str
    left_file: str  # for example the settlement file, delimiter by suffix: .psv is pipe, otherwise comma
    right_snapshot_file: str  # frozen export of the operational records the baseline read
    right_query: str  # approved named query over the live operational records
    right_query_params: Mapping[str, str | int]
    baseline_format: BaselineFormat
    file_cap: CapabilityRef
    query_cap: CapabilityRef
    match_cap: CapabilityRef
    digest_fields: Sequence[str]  # columns that define the content of a right-hand record
    key_field: str = "trade_ref"
    amount_field: str = "amount"
    currency_field: str = "currency"
    tolerance: str = "0"
    max_rows: int = 50_000


@dataclass(frozen=True)
class Disagreement:
    key: str
    reason: str
    baseline: str
    candidate: str
    detail: Mapping[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "key": self.key, "reason": self.reason, "baseline": self.baseline, "candidate": self.candidate,
            "detail": dict(self.detail),
        }


@dataclass(frozen=True)
class SnapshotCheck:
    baseline_left_sha256: str | None
    baseline_right_sha256: str | None
    left_sha256: str | None
    right_snapshot_sha256: str | None
    right_snapshot_content_sha256: str | None
    right_query_content_sha256: str | None
    same_snapshot: bool

    def to_dict(self) -> dict[str, Any]:
        return dict(self.__dict__)


@dataclass(frozen=True)
class Timing:
    started_at: datetime
    finished_at: datetime

    def to_dict(self) -> dict[str, str]:
        return {"started_at": self.started_at.isoformat(), "finished_at": self.finished_at.isoformat()}


@dataclass(frozen=True)
class ShadowReport:
    outcome: Outcome
    reason_codes: tuple[str, ...]
    snapshot: SnapshotCheck
    baseline_counts: Mapping[str, int] | None
    candidate_counts: Mapping[str, int] | None
    candidate_result_sha256: str | None
    compared_keys: int
    agreed_keys: int
    disagreements: tuple[Disagreement, ...]
    write_capabilities_registered: int | None
    timing: Timing

    def content(self) -> dict[str, Any]:
        """The deterministic part: the same inputs always give the same content."""
        return {
            "kind": "shadow_comparison",
            "outcome": self.outcome.value,
            "reason_codes": list(self.reason_codes),
            "agreement_is_not_correctness": True,
            "snapshot": self.snapshot.to_dict(),
            "baseline_counts": None if self.baseline_counts is None else dict(self.baseline_counts),
            "candidate_counts": None if self.candidate_counts is None else dict(self.candidate_counts),
            "candidate_result_sha256": self.candidate_result_sha256,
            "compared_keys": self.compared_keys,
            "agreed_keys": self.agreed_keys,
            "disagreements": [d.to_dict() for d in self.disagreements],
            "write_capabilities_registered": self.write_capabilities_registered,
        }

    def to_dict(self) -> dict[str, Any]:
        c = self.content()
        digest = hashlib.sha256(json.dumps(c, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
        return {**c, "content_sha256": digest, "timing": self.timing.to_dict()}
