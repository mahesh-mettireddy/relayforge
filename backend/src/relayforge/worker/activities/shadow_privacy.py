"""The output privacy filter of deterministic reads, aware of declared business fields (ADR-29).

A reconciliation needs the exact amounts, dates and identifiers of its records. A natural-language PII model
reads `168400.02` as a phone number and `SYN-CUST-0022` as a person, and masking either corrupts the business
result. The contract therefore declares `exact_fields`: the column and key names whose values carry business
identifiers and amounts and are reproduced exactly. Everything else is still scanned by the inner filter
(Presidio in production), and a declared field is the only way to skip the scan:

- a file body is parsed by its suffix (`.csv`, `.psv`, `.json`) and filtered cell by cell or key by key. A
  body without a known suffix is scanned as a whole.
- when no cell changed, the body is returned byte for byte, so the adapter's content hash still holds. When
  a scanned cell was masked, the body differs from its hash, and `run_shadow` reports INPUT_ALTERED and
  INCONCLUSIVE. A masked value never reaches a comparison.
- a declared name exempts the scalar values stored under that key only. A key that holds an object or a list
  is never exempt: its children are scanned unless they are themselves declared scalar fields.
- the first row of a delimited file is scanned like any other row, unless the cell names a declared field. A
  file without a header row is therefore scanned in full.
- only the known envelopes of the file adapter (`sha256`, `source` next to `text`) and of
  `compute.match_records` (`spec`, `counts`, `entries`, `result_sha256`) are structural, at the top level of
  a payload with exactly those keys and a SHA-256 digest of the right shape. They carry no free text: the
  compute inputs are values that already passed this filter. The same names anywhere else are scanned.

An empty `exact_fields` gives the inner filter unchanged. The declaration is part of the published contract
and is stored with each artifact. Every non-declared string is scanned in one batch call, so a filter failure
still fails the read closed (the inner filter raises). Mapping keys are the names of an approved query or
manifest, not data, and are not scanned.
"""

from __future__ import annotations

import csv
import io
import json
import re
from collections import Counter
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from relayforge.application.ports.core import PrivacyFilter
from relayforge.application.ports.types import FilterRequest, FilterResult
from relayforge.domain.ids import TenantContext

_HEX64 = re.compile(r"^[0-9a-f]{64}$")
# (all keys of the envelope, the structural keys among them, the key that holds the digest)
_FILE_ENVELOPE = (frozenset({"text", "sha256", "source"}), frozenset({"sha256", "source"}), "sha256")
_COMPUTE_ENVELOPE = (
    frozenset({"spec", "counts", "entries", "result_sha256"}),
    frozenset({"spec", "counts", "entries", "result_sha256"}),
    "result_sha256",
)
_DELIMITERS = {".csv": ",", ".psv": "|"}


@dataclass(frozen=True)
class _Slot:
    index: int


class _Collector:
    def __init__(self) -> None:
        self.strings: list[str] = []

    def slot(self, text: str) -> _Slot:
        self.strings.append(text)
        return _Slot(len(self.strings) - 1)


def _fill(template: Any, values: list[str]) -> Any:
    if isinstance(template, _Slot):
        return values[template.index]
    if isinstance(template, dict):
        return {k: _fill(v, values) for k, v in template.items()}
    if isinstance(template, list):
        return [_fill(v, values) for v in template]
    return template


class StructuredFieldFilter:
    def __init__(self, inner: PrivacyFilter, exact_fields: frozenset[str]) -> None:
        self._inner = inner
        self._exact = exact_fields

    def _walk(self, value: Any, c: _Collector, exact: bool) -> Any:
        """`exact` is true only for a string stored directly under a declared key. Nothing else is exempt."""
        if value is None or isinstance(value, bool | int | float):
            return value
        if isinstance(value, str):
            return value if exact else c.slot(value)
        if isinstance(value, Mapping):
            return {k: self._walk(v, c, isinstance(k, str) and k in self._exact) for k, v in value.items()}
        if isinstance(value, list | tuple):
            return [self._walk(v, c, False) for v in value]
        return value  # an unknown type is left to the inner filter, which rejects it

    def _envelope(self, payload: Mapping[str, Any]) -> frozenset[str]:
        """The structural top-level keys of a known adapter envelope, or none."""
        for keys, structural, digest in (_FILE_ENVELOPE, _COMPUTE_ENVELOPE):
            value = payload.get(digest)
            if set(payload) == keys and isinstance(value, str) and _HEX64.match(value):
                return structural
        return frozenset()

    def _walk_payload(self, payload: Mapping[str, Any], c: _Collector) -> dict[str, Any]:
        structural = self._envelope(payload)
        return {
            k: v if k in structural else self._walk(v, c, isinstance(k, str) and k in self._exact)
            for k, v in payload.items()
        }

    def _body(self, text: str, source: str, c: _Collector) -> Any:
        """A template for the file body. Returns a `_Slot` for an unstructured body."""
        suffix = source[source.rfind(".") :] if "." in source else ""
        if suffix == ".json":
            try:
                return ("json", self._walk(json.loads(text), c, False))
            except json.JSONDecodeError:
                return c.slot(text)
        if suffix in _DELIMITERS:
            try:
                rows = list(
                    csv.reader(io.StringIO(text, newline=""), delimiter=_DELIMITERS[suffix], strict=True)
                )
            except csv.Error:
                return c.slot(text)
            if not rows:
                return c.slot(text)
            header = [cell if cell in self._exact else c.slot(cell) for cell in rows[0]]
            names = rows[0]  # the declared column names of the body, from the file as read
            table = [header] + [
                [
                    cell if (i < len(names) and names[i] in self._exact) else c.slot(cell)
                    for i, cell in enumerate(r)
                ]
                for r in rows[1:]
            ]
            return ("csv", suffix, table)
        return c.slot(text)

    @staticmethod
    def _render(body: Any, values: list[str], original: str) -> str:
        if isinstance(body, _Slot):
            return values[body.index]
        kind = body[0]
        if kind == "json":
            rebuilt = _fill(body[1], values)
            return original if rebuilt == json.loads(original) else json.dumps(rebuilt, sort_keys=True)
        out = io.StringIO(newline="")
        writer = csv.writer(out, delimiter=_DELIMITERS[body[1]], lineterminator="\n")
        table = [[_fill(cell, values) for cell in row] for row in body[2]]
        writer.writerows(table)
        rendered = out.getvalue()
        parsed = list(csv.reader(io.StringIO(original, newline=""), delimiter=_DELIMITERS[body[1]]))
        return original if parsed == table else rendered

    async def filter(self, ctx: TenantContext, request: FilterRequest) -> FilterResult:
        if not self._exact:
            return await self._inner.filter(ctx, request)
        c = _Collector()
        payload = dict(request.payload)
        body: Any = None
        text = payload.get("text")
        if isinstance(text, str) and isinstance(payload.get("source"), str) and "sha256" in payload:
            body = self._body(text, payload["source"], c)
            payload["text"] = None
        template = self._walk_payload(payload, c)
        scanned = await self._inner.filter(ctx, FilterRequest({"values": list(c.strings)}, request.direction))
        if not scanned.allowed or scanned.sanitized is None:
            return FilterResult(allowed=False, sanitized=None, counters=dict(scanned.counters))
        values = list(scanned.sanitized["values"])
        result = _fill(template, values)
        if body is not None:
            result["text"] = self._render(body, values, text)  # type: ignore[arg-type]
        counters: Counter[str] = Counter(scanned.counters)
        return FilterResult(allowed=True, sanitized=result, counters=dict(counters))
