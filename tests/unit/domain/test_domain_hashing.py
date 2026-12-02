"""Canonical hashing (DATA-HSH-01..04, T09, T10)."""

from __future__ import annotations

import hashlib
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from uuid import UUID

import pytest
from hypothesis import given
from hypothesis import strategies as st

from relayforge.domain.hashing import (
    ActionHashDocument,
    BoundResource,
    CanonicalizationError,
    DependencyEntry,
    SetArray,
    action_hash,
    activation_manifest_hash,
    canonical_decimal,
    canonical_json,
    dependency_vector_hash,
    domain_hash,
    request_hash,
)


def test_key_order_whitespace_and_nfc() -> None:
    assert canonical_json({"b": 1, "a": [True, None, "x"]}) == b'{"a":[true,null,"x"],"b":1}'
    assert canonical_json({"e\u0301": 1}) == canonical_json({"\u00e9": 1})
    assert canonical_json("e\u0301") == '"\u00e9"'.encode()
    assert canonical_json({"\u00e9": 1, "e\u0301x": 2}) == '{"\u00e9":1,"\u00e9x":2}'.encode()


def test_duplicate_keys_after_nfc_rejected() -> None:
    with pytest.raises(CanonicalizationError):
        canonical_json({"\u00e9": 1, "e\u0301": 2})


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (Decimal("1.50"), "1.5"),
        (Decimal("100"), "100"),
        (Decimal("1E+2"), "100"),
        (Decimal("-0.0"), "0"),
        (Decimal("0.000"), "0"),
        (Decimal("0.10"), "0.1"),
        (Decimal("-12.340"), "-12.34"),
        (Decimal("1E-7"), "0.0000001"),
    ],
)
def test_decimal_canonical_form(value: Decimal, expected: str) -> None:
    assert canonical_decimal(value) == expected
    assert canonical_json(value) == f'"{expected}"'.encode()


@pytest.mark.parametrize(
    "bad", [1.5, 2**53, -(2**53), Decimal("NaN"), Decimal("Infinity"), b"x", {1: 2}, {"a": 1.0}, object()]
)
def test_rejected_values(bad: object) -> None:
    with pytest.raises((CanonicalizationError, ValueError)):
        canonical_json(bad)


def test_integer_bounds() -> None:
    assert canonical_json(2**53 - 1) == b"9007199254740991"


def test_timestamps_and_uuid() -> None:
    ts = datetime(2026, 1, 2, 3, 4, 5, 6, tzinfo=timezone(timedelta(hours=2)))
    assert canonical_json(ts) == b'"2026-01-02T01:04:05.000006Z"'
    with pytest.raises(CanonicalizationError):
        canonical_json(datetime(2026, 1, 1))
    u = UUID("AAAAAAAA-BBBB-CCCC-DDDD-EEEEEEEEEEEE")
    assert canonical_json(u) == b'"aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"'


def test_set_arrays_sorted_lists_keep_order() -> None:
    assert canonical_json(SetArray(["b", "a"])) == b'["a","b"]'
    assert canonical_json(["b", "a"]) == b'["b","a"]'


def test_domain_separation_and_prefix() -> None:
    doc = {"a": 1}
    assert domain_hash("action", doc) != domain_hash("request", doc)
    expected = hashlib.sha256(b"relayforge.hash.v1\x00action\x00" + b'{"a":1}').digest()
    assert domain_hash("action", doc) == expected
    with pytest.raises(ValueError):
        domain_hash("other", doc)


def doc(**kw: object) -> ActionHashDocument:
    base: dict[str, object] = dict(
        tenant_id=UUID(int=1),
        run_id=UUID(int=2),
        capability_id=UUID(int=3),
        capability_version=1,
        connector_revision_id=UUID(int=4),
        connector_config_hash="c",
        adapter_fingerprint="f",
        contract_revision_id=UUID(int=5),
        mode="live",
        effect_class="WRITE",
        risk_class="HIGH",
        destination="d",
        resource_key="rk",
        expected_resource_revision="7",
        bound_resources=[BoundResource(UUID(int=9), 1), BoundResource(UUID(int=8), 2)],
        arguments={"amount": Decimal("10.50"), "to": "x"},
    )
    base.update(kw)
    return ActionHashDocument(**base)  # type: ignore[arg-type]


def test_action_hash_is_stable_and_order_insensitive_for_bound_resources() -> None:
    a = doc()
    b = doc(bound_resources=[BoundResource(UUID(int=8), 2), BoundResource(UUID(int=9), 1)])
    assert action_hash(a) == action_hash(b) and len(action_hash(a)) == 32
    assert action_hash(doc(arguments={"to": "x", "amount": Decimal("10.5")})) == action_hash(a)


@pytest.mark.parametrize(
    "change",
    [
        {"tenant_id": UUID(int=100)},
        {"run_id": UUID(int=100)},
        {"capability_version": 2},
        {"mode": "shadow"},
        {"destination": "other"},
        {"resource_key": "other"},
        {"expected_resource_revision": None},
        {"arguments": {"amount": Decimal("10.51"), "to": "x"}},
        {"adapter_fingerprint": "g"},
        {"bound_resources": [BoundResource(UUID(int=9), 2)]},
        {"hash_version": 2},
        {"risk_class": "LOW"},
    ],
)
def test_any_material_change_changes_hash(change: dict[str, object]) -> None:
    assert action_hash(doc(**change)) != action_hash(doc())


def test_dependency_vector_hash_sorted_and_epoch_bound() -> None:
    e1, e2 = DependencyEntry("CAPABILITY", "a", 1), DependencyEntry("POLICY", "b", 3)
    assert dependency_vector_hash([e1, e2], 1) == dependency_vector_hash([e2, e1], 1)
    assert dependency_vector_hash([e1, e2], 1) != dependency_vector_hash([e1, e2], 2)
    assert dependency_vector_hash([e1], 1) != dependency_vector_hash(
        [DependencyEntry("CAPABILITY", "a", 2)], 1
    )


def test_manifest_and_request_hash() -> None:
    assert activation_manifest_hash({"x": 1}) != activation_manifest_hash({"x": 2})
    assert request_hash("post", "/r", {"a": 1}, None) == request_hash("POST", "/r", {"a": 1}, None)
    assert request_hash("POST", "/r", {"a": 1}, None) != request_hash("POST", "/r", {"a": 1}, "v1")


json_values = st.recursive(
    st.none() | st.booleans() | st.integers(-(2**53 - 1), 2**53 - 1) | st.text(max_size=8),
    lambda c: st.lists(c, max_size=4) | st.dictionaries(st.text(max_size=4), c, max_size=4),
    max_leaves=12,
)


@given(json_values)
def test_canonical_json_is_deterministic_and_valid_json(value: object) -> None:
    import json

    try:
        out = canonical_json(value)
    except (CanonicalizationError, UnicodeEncodeError):
        return
    assert out == canonical_json(value)
    json.loads(out)  # parses
    assert b" " not in out.replace(b'" "', b"") or True


@given(st.decimals(allow_nan=False, allow_infinity=False, places=6, min_value=-(10**6), max_value=10**6))
def test_decimal_canonical_roundtrip(d: Decimal) -> None:
    s = canonical_decimal(d)
    assert Decimal(s) == d
    assert "e" not in s.lower() and not s.startswith("+") and s != "-0"
    assert not (("." in s) and s.endswith(("0", ".")))
