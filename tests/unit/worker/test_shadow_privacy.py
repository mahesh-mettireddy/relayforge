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
    return FilterRequest({"text": text, "sha256": "a" * 64, "source": source}, "OUTPUT")


@pytest.mark.asyncio
async def test_declared_columns_are_exact_and_the_body_is_returned_byte_for_byte() -> None:
    inner = Masking()
    text = "trade_ref,amount,note\nT-1,168400.02,hello\nT-2,5.10,there\n"
    out = await StructuredFieldFilter(inner, frozenset({"trade_ref", "amount"})).filter(CTX, read(text, "a.csv"))
    assert out.allowed and out.sanitized is not None
    assert out.sanitized["text"] == text and inner.seen == ["note", "hello", "there"]  # the undeclared header cell and column were scanned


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
    flt = StructuredFieldFilter(inner, frozenset({"trade_ref", "difference"}))
    out = await flt.filter(CTX, read(text, "baseline.json"))
    assert out.sanitized is not None and out.sanitized["text"] == text and inner.seen == ["plain text"]
    rows = await StructuredFieldFilter(Masking(), frozenset({"difference"})).filter(
        CTX, FilterRequest({"rows": [{"trade_ref": "T-1", "memo": "acct 12345"}]}, "OUTPUT")
    )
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


def sha() -> str:
    return "a" * 64


@pytest.mark.asyncio
async def test_b2_01_declaring_a_container_name_does_not_exempt_its_subtree() -> None:
    """Round B B2-01: `rows` declared must not let a free-text memo column through."""
    payload = {"rows": [{"memo": "Call John Smith 555-1234", "amount": "168400.02"}], "other": "John 5551"}
    out = await StructuredFieldFilter(Masking(), frozenset({"rows", "amount"})).filter(
        CTX, FilterRequest(payload, "OUTPUT")
    )
    assert out.sanitized == {"rows": [{"memo": "<MASKED>", "amount": "168400.02"}], "other": "<MASKED>"}


@pytest.mark.asyncio
async def test_b2_01_a_declared_name_keeps_only_scalar_values_and_lists_are_scanned() -> None:
    payload = {"rows": [{"amount": ["call 5551234"], "currency": "USD"}]}
    out = await StructuredFieldFilter(Masking(), frozenset({"amount", "currency"})).filter(
        CTX, FilterRequest(payload, "OUTPUT")
    )
    assert out.sanitized == {"rows": [{"amount": ["<MASKED>"], "currency": "USD"}]}


@pytest.mark.asyncio
async def test_b2_02_structural_names_are_exempt_only_in_the_known_envelopes() -> None:
    payload = {"rows": [{"source": "John Smith 555-1234", "spec": "ssn 123-45-6789", "memo": "x"}]}
    out = await StructuredFieldFilter(Masking(), frozenset({"amount"})).filter(CTX, FilterRequest(payload, "OUTPUT"))
    assert out.sanitized == {"rows": [{"source": "<MASKED>", "spec": "<MASKED>", "memo": "x"}]}
    csv_text = "memo,source,amount\nx,Jane Roe 555,1.00\n"
    got = await StructuredFieldFilter(Masking(), frozenset({"amount"})).filter(CTX, read(csv_text, "a.csv"))
    assert got.sanitized is not None and "Jane Roe 555" not in got.sanitized["text"]


@pytest.mark.asyncio
async def test_b2_02_the_file_and_compute_envelopes_keep_their_hashes() -> None:
    flt = StructuredFieldFilter(Masking(), frozenset({"amount"}))
    file_env = {"text": "amount\n1.00\n", "sha256": sha(), "source": "dir/a.csv"}
    kept = await flt.filter(CTX, FilterRequest(file_env, "OUTPUT"))
    assert kept.sanitized == file_env
    compute = {"spec": {"key_field": "trade_ref"}, "counts": {"matched": 12345}, "entries": [{"key": "T-100"}],
               "result_sha256": sha()}
    assert (await flt.filter(CTX, FilterRequest(compute, "OUTPUT"))).sanitized == compute
    fake = {**compute, "result_sha256": "John Smith 555-1234"}  # not a digest: no exemption
    assert (await flt.filter(CTX, FilterRequest(fake, "OUTPUT"))).sanitized is not None
    assert (await flt.filter(CTX, FilterRequest(fake, "OUTPUT"))).sanitized["spec"]["key_field"] == "trade_ref"  # type: ignore[index]
    assert (await flt.filter(CTX, FilterRequest(fake, "OUTPUT"))).sanitized["result_sha256"] == "<MASKED>"  # type: ignore[index]


@pytest.mark.asyncio
async def test_b2_03_a_headerless_csv_does_not_leak_its_first_row() -> None:
    out = await StructuredFieldFilter(Masking(), frozenset({"amount"})).filter(
        CTX, read("John Smith,555-1234\nAlice,999\n", "a.csv")
    )
    assert out.sanitized is not None
    assert out.sanitized["text"] == "John Smith,<MASKED>\nAlice,<MASKED>\n"


@pytest.mark.asyncio
async def test_b2_03_header_cells_are_scanned_and_a_normal_header_keeps_the_body() -> None:
    inner = Masking()
    text = "trade_ref,amount\nT-1,1.00\n"
    out = await StructuredFieldFilter(inner, frozenset({"trade_ref", "amount"})).filter(CTX, read(text, "a.csv"))
    assert out.sanitized is not None and out.sanitized["text"] == text and inner.seen == []
    other = Masking()
    await StructuredFieldFilter(other, frozenset({"amount"})).filter(CTX, read("trade_ref,amount\nT-1,1.00\n", "a.csv"))
    assert "trade_ref" in other.seen  # an undeclared header cell is scanned
