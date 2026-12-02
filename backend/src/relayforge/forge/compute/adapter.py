"""compute.* as a READ capability through the Forge registry (ADR-21).

It has no network scope and no credential (`credential_requirements = {"provider": "none"}`). It reads nothing
and writes nothing: the inputs are the call arguments and the output is a pure function of them. Because it is
registered like any read adapter, every call passes registration, the default-deny policy and the output
privacy filter. The model never computes a figure that matters.
"""

from __future__ import annotations

from dataclasses import replace
from decimal import Decimal, InvalidOperation
from typing import Any

from relayforge.application.ports.types import ReadCall, ReadResult, ValidationOutcome
from relayforge.domain.descriptor import AdapterDescriptor
from relayforge.domain.ids import CapabilityId, TenantContext
from relayforge.domain.values import DataClassification
from relayforge.forge.compute.match import MAX_RECORDS_PER_SIDE, MatchInputError, MatchSpec, match_records
from relayforge.forge.descriptors import read_descriptor

CAPABILITY_KEY = "compute.match_records"
DESTINATION = "compute:builtin"
_ARGS = {"left", "right", "key_field", "amount_field", "currency_field", "tolerance"}

INPUT_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["left", "right"],
    "properties": {
        "left": {"type": "array", "maxItems": MAX_RECORDS_PER_SIDE, "items": {"type": "object"}},
        "right": {"type": "array", "maxItems": MAX_RECORDS_PER_SIDE, "items": {"type": "object"}},
        "key_field": {"type": "string"},
        "amount_field": {"type": "string"},
        "currency_field": {"type": "string"},
        "tolerance": {"type": "string", "description": "non-negative decimal string, default 0"},
    },
}
OUTPUT_SCHEMA = {
    "type": "object",
    "required": ["spec", "counts", "entries", "result_sha256"],
}


def match_records_descriptor(capability_id: CapabilityId) -> AdapterDescriptor:
    base = read_descriptor(
        adapter_id="compute",
        capability_id=capability_id,
        capability_key=CAPABILITY_KEY,
        data_classification=DataClassification.CONFIDENTIAL,
        input_schema=INPUT_SCHEMA,
        output_schema=OUTPUT_SCHEMA,
        egress_requirements={"network": "none"},
        resource_resolver="none",
        timeout_ms=10_000,
    )
    return replace(base, credential_requirements={"provider": "none"}, validation_method="deterministic")


def _spec(args: Any) -> tuple[MatchSpec, Any, Any]:
    if not isinstance(args, dict) or not {"left", "right"} <= set(args) or set(args) - _ARGS:
        raise MatchInputError("arguments are {left, right} plus optional field names and tolerance")
    left, right = args["left"], args["right"]
    if not isinstance(left, list) or not isinstance(right, list):
        raise MatchInputError("left and right are arrays")
    defaults = MatchSpec()
    tol = args.get("tolerance", "0")
    if not isinstance(tol, str):
        raise MatchInputError("tolerance is a decimal string")
    try:
        tolerance = Decimal(tol)
    except InvalidOperation as exc:
        raise MatchInputError("tolerance is not a decimal") from exc
    names = [args.get(n, getattr(defaults, n)) for n in ("key_field", "amount_field", "currency_field")]
    if not all(isinstance(n, str) for n in names):
        raise MatchInputError("field names are strings")
    spec = MatchSpec(key_field=names[0], amount_field=names[1], currency_field=names[2], tolerance=tolerance)
    return spec, left, right


class MatchRecordsAdapter:
    async def validate_input(self, call: ReadCall) -> ValidationOutcome:
        try:
            spec, left, right = _spec(dict(call.arguments))
            match_records(left, right, spec)  # same parse as the read, so validation cannot disagree with it
        except MatchInputError as exc:
            return ValidationOutcome(ok=False, errors=(str(exc),))
        return ValidationOutcome(ok=True)

    async def read(self, ctx: TenantContext, call: ReadCall) -> ReadResult:
        spec, left, right = _spec(dict(call.arguments))
        return ReadResult(
            data=match_records(left, right, spec), resource_version=None, truncated=False,
            provenance=(CAPABILITY_KEY,),
        )
