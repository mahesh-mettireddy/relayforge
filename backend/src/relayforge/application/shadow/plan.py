"""The deterministic execution plan of a published contract (ADR-29). Pure, no I/O.

A contract revision opts in with `step_graph.execution_mode = "deterministic"` and a
`step_graph.deterministic` block. Anything else keeps the planner path, and a block that is present but
malformed fails closed. The plan only names capabilities by key. Their identities, grants and the
policy come from stored state.

Run inputs name the files and query parameters of one run. They are plain strings and integers, validated
here, and the file adapter confines every path again.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Any

from relayforge.application.shadow.model import BaselineFormat, CapabilityRef, ShadowSpec
from relayforge.domain.ids import CapabilityId

EXECUTION_MODE = "deterministic"
CAPABILITY_ROLES = ("file", "query", "match")
INPUT_FILES = ("baseline_file", "left_file", "right_snapshot_file")
_KEY = re.compile(r"^[A-Za-z][A-Za-z0-9_.-]{0,99}$")
_FORMAT_FIELDS = (
    "key_field",
    "exceptions_field",
    "category_field",
    "difference_field",
    "inputs_field",
    "left_input",
    "right_input",
    "matched_category",
)
MAX_ROWS_LIMIT = 50_000
# Names that can never be declared exact (B2-01): a container holds many fields, and a free-text field is the
# reason the filter exists. The check is on the lower-cased name.
_CONTAINER_NAMES = frozenset({
    "rows", "row", "entries", "items", "data", "result", "results", "records", "columns", "inputs", "rules",
    "exceptions", "counts", "spec", "payload", "body",
})  # fmt: skip
_FREE_TEXT_NAMES = frozenset({
    "memo", "note", "notes", "comment", "comments", "description", "text", "name", "email", "phone",
    "address", "narrative", "remark", "remarks", "message", "free_text", "title", "subject",
})  # fmt: skip
MIXED_MODE = "MIXED_MODE"


class PlanInvalid(ValueError):
    """The declared plan or the run inputs cannot be executed. `code` is a stable reason code."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class DeterministicPlan:
    capability_keys: Mapping[str, str]  # role -> capability key
    query: str
    baseline_format: BaselineFormat
    digest_fields: tuple[str, ...]
    key_field: str
    amount_field: str
    currency_field: str
    tolerance: str
    max_rows: int
    explain: bool
    exact_fields: tuple[str, ...] = ()  # names reproduced exactly, never masked (see shadow_privacy)


def _fail(message: str) -> PlanInvalid:
    return PlanInvalid("DETERMINISTIC_PLAN_INVALID", message)


def _text(value: Any, what: str) -> str:
    if not isinstance(value, str) or not value or len(value) > 255:
        raise _fail(f"{what} must be a non-empty string")
    return value


def is_deterministic(step_graph: Any) -> bool:
    """True only when the revision explicitly declares the mode. Other values fail closed in `parse_plan`."""
    return (
        isinstance(step_graph, dict)
        and "execution_mode" in step_graph
        and (step_graph["execution_mode"] != "planner")
    )


EXACT_FIELD_ENTITY = "EXACT_FIELD"


def exact_field_rules(names: Iterable[str], data_class: str) -> list[dict[str, str]]:
    """The privacy-version classification rules that approve exact fields, one per name (B2-04)."""
    return [
        {"rule_id": f"exact-field:{n}", "entity_type": EXACT_FIELD_ENTITY, "field": n,
         "data_class": data_class, "handling": "ALLOW"}
        for n in names
    ]  # fmt: skip


def unapproved_exact_fields(names: Iterable[str], rules: Any) -> list[str]:
    """The declared names that no ALLOW rule of the privacy version's `classification_rules` approves."""
    approved = {
        r.get("field")
        for r in (rules if isinstance(rules, list) else [])
        if isinstance(r, dict) and r.get("entity_type") == EXACT_FIELD_ENTITY and r.get("handling") == "ALLOW"
    }
    return sorted(n for n in names if n not in approved)


def mixed_mode_reason(step_graph: Any, approval_policy: Any) -> str | None:
    """Why a deterministic contract also asks for something only the planner path provides, or None.

    A deterministic contract has no planner steps, no planning context and no approval requirement: the
    mode never runs them, so accepting them would silently drop what the author asked for (B1-01)."""
    if isinstance(step_graph, dict):
        if step_graph.get("steps"):
            return "the contract carries planner steps"
        if step_graph.get("context"):
            return "the contract carries a planning context"
    if isinstance(approval_policy, dict) and any(v is not None for v in approval_policy.values()):
        return "the contract carries an approval policy requirement"
    return None


def parse_plan(step_graph: Any) -> DeterministicPlan:
    if not isinstance(step_graph, dict) or step_graph.get("execution_mode") != EXECUTION_MODE:
        raise _fail("the contract does not declare the deterministic execution mode")
    reason = mixed_mode_reason(step_graph, None)
    if reason:
        raise _fail(f"{MIXED_MODE}: {reason}")
    block = step_graph.get("deterministic")
    if not isinstance(block, dict):
        raise _fail("the deterministic block is missing")
    unknown = set(block) - {
        "capabilities",
        "query",
        "baseline_format",
        "digest_fields",
        "key_field",
        "amount_field",
        "currency_field",
        "tolerance",
        "max_rows",
        "explain",
        "exact_fields",
    }
    if unknown:
        raise _fail("the deterministic block has unknown fields: " + ", ".join(sorted(unknown)))
    caps = block.get("capabilities")
    if not isinstance(caps, dict) or set(caps) != set(CAPABILITY_ROLES):
        raise _fail("capabilities must name file, query and match")
    keys = {role: _text(caps[role], f"capabilities.{role}") for role in CAPABILITY_ROLES}
    fmt = block.get("baseline_format")
    if not isinstance(fmt, dict) or not isinstance(fmt.get("category_map"), dict) or not fmt["category_map"]:
        raise _fail("baseline_format.category_map is required")
    if not all(isinstance(k, str) and isinstance(v, str) for k, v in fmt["category_map"].items()):
        raise _fail("baseline_format.category_map maps strings to strings")
    extra = set(fmt) - {"category_map", *_FORMAT_FIELDS}
    if extra:
        raise _fail("baseline_format has unknown fields")
    declared = {k: _text(fmt[k], f"baseline_format.{k}") for k in _FORMAT_FIELDS if k in fmt}
    digest = block.get("digest_fields")
    if not isinstance(digest, list) or not digest or len(set(digest)) != len(digest):
        raise _fail("digest_fields is a non-empty list of unique names")
    digest_fields = tuple(_text(d, "digest_fields") for d in digest)
    key_field = _text(block.get("key_field", "trade_ref"), "key_field")
    amount_field = _text(block.get("amount_field", "amount"), "amount_field")
    currency_field = _text(block.get("currency_field", "currency"), "currency_field")
    if not {key_field, amount_field, currency_field} <= set(digest_fields):
        raise _fail("digest_fields must include the key, amount and currency fields")
    tolerance = block.get("tolerance", "0")
    try:
        if not isinstance(tolerance, str) or Decimal(tolerance) < 0:
            raise InvalidOperation
    except InvalidOperation as exc:
        raise _fail("tolerance is a non-negative decimal string") from exc
    max_rows = block.get("max_rows", 1000)
    if isinstance(max_rows, bool) or not isinstance(max_rows, int) or not 1 <= max_rows <= MAX_ROWS_LIMIT:
        raise _fail("max_rows is an integer from 1 to 50000")
    explain = block.get("explain", False)
    if not isinstance(explain, bool):
        raise _fail("explain is a boolean")
    exact = block.get("exact_fields", [])
    if not isinstance(exact, list) or len(set(exact)) != len(exact) or len(exact) > 100:
        raise _fail("exact_fields is a list of unique names")
    exact_fields = tuple(_text(f, "exact_fields") for f in exact)
    refused = sorted(f for f in exact_fields if f.strip().lower() in _CONTAINER_NAMES | _FREE_TEXT_NAMES)
    if refused:
        raise _fail("exact_fields names a container or a free-text field: " + ", ".join(refused))
    query = block.get("query")
    if not isinstance(query, str) or not _KEY.match(query):
        raise _fail("query names an approved named query")
    return DeterministicPlan(
        keys,
        query,
        BaselineFormat(category_map=dict(fmt["category_map"]), **declared),
        digest_fields,
        key_field,
        amount_field,
        currency_field,
        tolerance,
        max_rows,
        explain,
        exact_fields,
    )


def run_inputs(input_refs: Any) -> tuple[dict[str, str], dict[str, str | int]]:
    """(files, query parameters) of one run. Both come from the stored `runs.input_refs`."""
    inputs = input_refs.get("inputs") if isinstance(input_refs, dict) else None
    if not isinstance(inputs, dict):
        raise PlanInvalid("RUN_INPUTS_INVALID", "the run has no inputs")
    files = {name: inputs.get(name) for name in INPUT_FILES}
    if not all(isinstance(v, str) and 0 < len(v) <= 255 for v in files.values()):
        raise PlanInvalid("RUN_INPUTS_INVALID", "baseline_file, left_file, right_snapshot_file are required")
    params = inputs.get("query_params", {})
    if not isinstance(params, dict) or len(params) > 16:
        raise PlanInvalid("RUN_INPUTS_INVALID", "query_params is a small object")
    clean: dict[str, str | int] = {}
    for key, value in params.items():
        if (
            not isinstance(key, str)
            or not _KEY.match(key)
            or isinstance(value, bool)
            or not isinstance(value, (str, int))
        ):
            raise PlanInvalid("RUN_INPUTS_INVALID", "query_params holds strings and integers")
        clean[key] = value
    return {k: str(v) for k, v in files.items()}, clean


def build_spec(
    plan: DeterministicPlan, refs: Mapping[str, tuple[CapabilityId, int]], input_refs: Any
) -> ShadowSpec:
    """`refs` maps each capability role to the stored (capability id, version) of a contract capability."""
    if set(refs) != set(CAPABILITY_ROLES):
        raise PlanInvalid("DETERMINISTIC_BINDING_INVALID", "a capability role is not bound")
    files, params = run_inputs(input_refs)
    cap = {role: CapabilityRef(refs[role][0], refs[role][1]) for role in CAPABILITY_ROLES}
    return ShadowSpec(
        baseline_file=files["baseline_file"],
        left_file=files["left_file"],
        right_snapshot_file=files["right_snapshot_file"],
        right_query=plan.query,
        right_query_params=params,
        baseline_format=plan.baseline_format,
        file_cap=cap["file"],
        query_cap=cap["query"],
        match_cap=cap["match"],
        digest_fields=plan.digest_fields,
        key_field=plan.key_field,
        amount_field=plan.amount_field,
        currency_field=plan.currency_field,
        tolerance=plan.tolerance,
        max_rows=plan.max_rows,
    )
