"""The structured output filter (ADR-29): declared business fields are exact, everything else is scanned."""

import json
from uuid import uuid4

import pytest

from relayforge.application.ports.types import FilterRequest, FilterResult
from relayforge.domain.ids import TenantContext, TenantId
from relayforge.worker.activities.shadow_privacy import StructuredFieldFilter

CTX = TenantContext(TenantId(uuid4()), None, "t")


class Masking:
    """Masks every string that contains a digit run of three or more and records what it was asked."""

    def __init__(self) -> None:
        self.seen: list[str] = []

    async def filter(self, ctx: TenantContext, request: FilterRequest) -> FilterResult:
        values = request.payload["values"]
        self.seen += values
        return FilterResult(True, {"values": ["<MASKED>" if any(c.isdigit() for c in v) and len(v) > 2 else v
                                               for v in values]}, {"MASKED": 1})


def read(text: str, source: str) -> FilterRequest:
    return FilterRequest({"text": text, "sha256": "h", "source": source}, "OUTPUT")


@pytest.mark.asyncio
async def test_declared_columns_are_exact_and_the_body_is_returned_byte_for_byte() -> None:
    inner = Masking()
    text = "trade_ref,amount,note\nT-1,168400.02,hello\nT-2,5.10,there\n"
    out = await StructuredFieldFilter(inner, frozenset({"trade_ref", "amount"})).filter(CTX, read(text, "a.csv"))
    assert out.allowed and out.sanitized is not None
    assert out.sanitized["text"] == text and inner.seen == ["hello", "there"]  # only the undeclared column was scanned


@pytest.mark.asyncio
async def test_a_masked_undeclared_cell_changes_the_body_so_the_comparison_sees_it() -> None:
    text = "trade_ref,amount,note\nT-1,1.00,call 5551234\n"
    out = await StructuredFieldFilter(Masking(), frozenset({"trade_ref", "amount"})).filter(CTX, read(text, "a.csv"))
    assert out.sanitized is not None and out.sanitized["text"] != text and "<MASKED>" in out.sanitized["text"]


@pytest.mark.asyncio
async def test_without_declared_fields_the_inner_filter_decides_everything() -> None:
    class Spy:
        called = False

        async def filter(self, ctx: TenantContext, request: FilterRequest) -> FilterResult:
            Spy.called = True
            return FilterResult(True, dict(request.payload), {})

    await StructuredFieldFilter(Spy(), frozenset()).filter(CTX, read("a,b\n1,2\n", "a.csv"))
    assert Spy.called


@pytest.mark.asyncio
async def test_json_bodies_and_structural_keys_and_rows() -> None:
    inner = Masking()
    doc = {"exceptions": [{"trade_ref": "T-1", "difference": "12.50"}], "title": "plain text"}
    text = json.dumps(doc)
    flt = StructuredFieldFilter(inner, frozenset({"exceptions"}))
    out = await flt.filter(CTX, read(text, "baseline.json"))
    assert out.sanitized is not None and out.sanitized["text"] == text and inner.seen == ["plain text"]
    rows = await flt.filter(CTX, FilterRequest({"rows": [{"trade_ref": "T-1", "memo": "acct 12345"}]}, "OUTPUT"))
    assert rows.sanitized == {"rows": [{"trade_ref": "<MASKED>", "memo": "<MASKED>"}]}  # nothing declared for rows
    declared = StructuredFieldFilter(Masking(), frozenset({"trade_ref"}))
    kept = await declared.filter(CTX, FilterRequest({"rows": [{"trade_ref": "T-1", "memo": "acct 12345"}]}, "OUTPUT"))
    assert kept.sanitized == {"rows": [{"trade_ref": "T-1", "memo": "<MASKED>"}]}


@pytest.mark.asyncio
async def test_a_blocking_inner_filter_blocks_the_read() -> None:
    class Block:
        async def filter(self, ctx: TenantContext, request: FilterRequest) -> FilterResult:
            return FilterResult(False, None, {"blocked.x": 1})

    out = await StructuredFieldFilter(Block(), frozenset({"a"})).filter(CTX, read("a\n1\n", "x.csv"))
    assert not out.allowed and out.sanitized is None
