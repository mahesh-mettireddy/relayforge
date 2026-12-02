"""compute.match_records: determinism, conservation and exact decimal arithmetic (T03, EVAL-37).

Property tests use hypothesis. Hand-computed cases state their own expected values.
"""

from __future__ import annotations

import json
import uuid
from decimal import Decimal

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from relayforge.application.ports.types import FilterRequest, FilterResult, ReadCall
from relayforge.domain.ids import CapabilityId, PrincipalId, TenantContext, TenantId
from relayforge.domain.policy import PolicyEffect, PolicyRule, PolicySet
from relayforge.domain.values import EffectClass, RunMode
from relayforge.forge.compute import (
    DESTINATION,
    MatchInputError,
    MatchRecordsAdapter,
    MatchSpec,
    match_records,
    match_records_descriptor,
)
from relayforge.forge.errors import PolicyDenied, Rejected
from relayforge.forge.registry import ForgeRegistry, ReadAuthorization

KEYS = st.sampled_from([f"K{i}" for i in range(8)])
CCY = st.sampled_from(["USD", "EUR", "usd"])
AMOUNT = st.builds(
    lambda sign, whole, frac: f"{sign}{whole}.{frac}",
    st.sampled_from(["", "-"]), st.integers(0, 10**6), st.text("0123456789", min_size=1, max_size=4),
)
RECORD = st.fixed_dictionaries({"trade_ref": KEYS, "amount": AMOUNT, "currency": CCY})
RECORDS = st.lists(RECORD, max_size=25)
SPEC = MatchSpec()


def categories(result: dict) -> dict[str, str]:  # type: ignore[type-arg]
    return {e["key"]: e["category"] for e in result["entries"]}


@given(RECORDS, RECORDS)
@settings(max_examples=200, deadline=None)
def test_deterministic(left: list[dict[str, str]], right: list[dict[str, str]]) -> None:
    a, b = match_records(left, right, SPEC), match_records(left, right, SPEC)
    assert json.dumps(a, sort_keys=True) == json.dumps(b, sort_keys=True)
    assert [e["key"] for e in a["entries"]] == sorted(e["key"] for e in a["entries"])


@given(RECORDS, RECORDS, st.randoms(use_true_random=False))
@settings(max_examples=200, deadline=None)
def test_category_does_not_depend_on_input_order(left: list, right: list, rnd) -> None:  # type: ignore[no-untyped-def, type-arg]
    l2, r2 = list(left), list(right)
    rnd.shuffle(l2)
    rnd.shuffle(r2)
    assert categories(match_records(left, right, SPEC)) == categories(match_records(l2, r2, SPEC))


@given(RECORDS, RECORDS)
@settings(max_examples=300, deadline=None)
def test_every_record_is_in_exactly_one_class(left: list, right: list) -> None:  # type: ignore[type-arg]
    res = match_records(left, right, SPEC)
    seen_left = [i for e in res["entries"] for i in e["left_rows"]]
    seen_right = [i for e in res["entries"] for i in e["right_rows"]]
    assert sorted(seen_left) == list(range(len(left)))
    assert sorted(seen_right) == list(range(len(right)))
    keys = [e["key"] for e in res["entries"]]
    assert len(keys) == len(set(keys)) == len(set(r["trade_ref"] for r in left + right))
    c = res["counts"]
    assert c["records_classified"] == len(left) + len(right)
    assert sum(c[k] for k in ("matched", "amount_mismatch", "currency_mismatch", "missing_in_left",
                              "missing_in_right", "duplicate_in_left", "duplicate_in_right",
                              "duplicate_in_both")) == c["keys"]


@given(st.integers(-10**12, 10**12), st.integers(-10**12, 10**12), st.integers(0, 4))
@settings(max_examples=200, deadline=None)
def test_difference_is_exact_decimal(a: int, b: int, scale: int) -> None:
    left = [{"trade_ref": "K", "amount": f"{Decimal(a).scaleb(-scale):f}", "currency": "USD"}]
    right = [{"trade_ref": "K", "amount": f"{Decimal(b).scaleb(-scale):f}", "currency": "USD"}]
    e = match_records(left, right, SPEC)["entries"][0]
    expected = Decimal(a - b).scaleb(-scale)  # integer arithmetic, then a power-of-ten shift: exact
    if a == b:
        assert e["category"] == "matched" and "difference" not in e
    else:
        assert e["category"] == "amount_mismatch" and Decimal(e["difference"]) == expected


def rec(key: str, amount: str, ccy: str = "USD") -> dict[str, str]:
    return {"trade_ref": key, "amount": amount, "currency": ccy}


def test_hand_computed_classes() -> None:
    left = [rec("A", "10.00"), rec("B", "5.10"), rec("C", "7.00", "EUR"), rec("D", "1.00"), rec("D", "1.00"),
            rec("E", "2.00"), rec("F", "3.00"), rec("F", "3.00")]
    right = [rec("A", "10.0000"), rec("B", "5.00"), rec("C", "7.00", "USD"), rec("D", "1.00"), rec("G", "4.00"),
             rec("F", "3.00"), rec("F", "3.00")]
    res = match_records(left, right, SPEC)
    assert categories(res) == {
        "A": "matched", "B": "amount_mismatch", "C": "currency_mismatch", "D": "duplicate_in_left",
        "E": "missing_in_right", "F": "duplicate_in_both", "G": "missing_in_left",
    }
    by = {e["key"]: e for e in res["entries"]}
    assert by["B"]["difference"] == "0.10"
    assert "difference" not in by["C"]  # different currencies are not comparable
    assert res["counts"]["records_classified"] == 15


def test_binary_float_trap_is_exact() -> None:
    # 0.1 + 0.2 != 0.3 in binary floating point. Decimal subtraction of the strings is exact.
    res = match_records([rec("K", "0.30")], [rec("K", "0.10")], SPEC)
    assert res["entries"][0]["difference"] == "0.20"


def test_tolerance_is_inclusive_and_exact() -> None:
    spec = MatchSpec(tolerance=Decimal("0.01"))
    assert categories(match_records([rec("K", "1.01")], [rec("K", "1.00")], spec)) == {"K": "matched"}
    assert categories(match_records([rec("K", "1.02")], [rec("K", "1.00")], spec)) == {"K": "amount_mismatch"}
    assert categories(match_records([rec("K", "1.00")], [rec("K", "1.01")], spec)) == {"K": "matched"}


def test_currency_is_checked_before_amount() -> None:
    res = match_records([rec("K", "1.00", "USD")], [rec("K", "1.00", "eur")], SPEC)
    assert categories(res) == {"K": "currency_mismatch"}
    assert match_records([rec("K", "1.00", "usd")], [rec("K", "1.00", "USD")], SPEC)["counts"]["matched"] == 1


def test_wide_amounts_do_not_round() -> None:
    big = "9" * 38
    res = match_records([rec("K", big)], [rec("K", "-" + big)], SPEC)
    assert Decimal(res["entries"][0]["difference"]) == 2 * int(big)


@pytest.mark.parametrize(
    "bad",
    [
        {"trade_ref": "K", "amount": 1.5, "currency": "USD"},  # float
        {"trade_ref": "K", "amount": True, "currency": "USD"},
        {"trade_ref": "K", "amount": "1e3", "currency": "USD"},
        {"trade_ref": "K", "amount": "NaN", "currency": "USD"},
        {"trade_ref": "K", "amount": "1,000.00", "currency": "USD"},
        {"trade_ref": "K", "amount": " 1.00", "currency": "USD"},
        {"trade_ref": "K", "amount": "", "currency": "USD"},
        {"trade_ref": "K", "amount": "1.00", "currency": "US"},
        {"trade_ref": "K", "amount": "1.00"},
        {"trade_ref": "", "amount": "1.00", "currency": "USD"},
        {"amount": "1.00", "currency": "USD"},
    ],
)
def test_malformed_records_are_refused(bad: dict[str, object]) -> None:
    with pytest.raises(MatchInputError):
        match_records([bad], [], SPEC)  # type: ignore[list-item]


def test_spec_rejects_bad_tolerance_and_field_names() -> None:
    for kw in ({"tolerance": Decimal("-1")}, {"tolerance": Decimal("NaN")}, {"key_field": "a b"}):
        with pytest.raises(MatchInputError):
            MatchSpec(**kw)  # type: ignore[arg-type]


# ----------------------------------------------------------------------------- through the Forge registry

TENANT = TenantId(uuid.uuid4())
CAP = CapabilityId(uuid.uuid4())
CTX = TenantContext(TENANT, PrincipalId(uuid.uuid4()), "unit")


class Policies:
    def __init__(self, rules: tuple[PolicyRule, ...]) -> None:
        self.rules = rules

    async def policy_for(self, ctx: TenantContext) -> PolicySet:
        return PolicySet(ctx.tenant_id, 1, self.rules)


class PassThrough:
    """Test double of the privacy port: passes the payload unchanged and records that it was consulted."""

    def __init__(self) -> None:
        self.calls = 0

    async def filter(self, ctx: TenantContext, request: FilterRequest) -> FilterResult:
        self.calls += 1
        return FilterResult(True, dict(request.payload), {})


ALLOW = (PolicyRule("allow-compute", PolicyEffect.ALLOW, frozenset({CAP}), frozenset({DESTINATION}),
                    frozenset({"confidential"})),)


def make(rules: tuple[PolicyRule, ...] = ALLOW) -> tuple[ForgeRegistry, PassThrough]:
    privacy = PassThrough()
    reg = ForgeRegistry(Policies(rules), privacy)  # type: ignore[arg-type]
    reg.register(TENANT, match_records_descriptor(CAP), MatchRecordsAdapter(), DESTINATION)
    return reg, privacy


def call(**args: object) -> ReadCall:
    return ReadCall(CAP, 1, args, 1)


async def test_descriptor_is_a_credentialless_read() -> None:
    d = match_records_descriptor(CAP)
    assert d.effect_class is EffectClass.READ and d.capability_key == "compute.match_records"
    assert d.credential_requirements == {"provider": "none"}
    assert d.egress_requirements == {"network": "none"}


async def test_runs_through_policy_and_privacy() -> None:
    reg, privacy = make()
    res = await reg.read(CTX, call(left=[rec("A", "1.00")], right=[rec("A", "1.00")]),
                         ReadAuthorization(RunMode.SHADOW, frozenset({CAP})))
    assert res.data["counts"]["matched"] == 1 and privacy.calls == 1


async def test_default_deny_without_a_rule_or_grant() -> None:
    reg, _ = make(rules=())
    with pytest.raises(PolicyDenied):
        await reg.read(CTX, call(left=[], right=[]), ReadAuthorization(RunMode.SHADOW, frozenset({CAP})))
    reg, _ = make()
    with pytest.raises(PolicyDenied):  # rule exists, but the principal holds no grant
        await reg.read(CTX, call(left=[], right=[]), ReadAuthorization(RunMode.SHADOW, frozenset()))


async def test_invalid_input_is_rejected_before_computing() -> None:
    reg, privacy = make()
    auth = ReadAuthorization(RunMode.SHADOW, frozenset({CAP}))
    for args in (
        {"left": [rec("A", "1.5e0")], "right": []},
        {"left": [], "right": [], "extra": 1},
        {"left": "x", "right": []},
        {"left": [], "right": [], "tolerance": 0.1},
        {"left": [], "right": [], "key_field": 5},
        {"left": []},
    ):
        with pytest.raises(Rejected):
            await reg.read(CTX, call(**args), auth)
    assert privacy.calls == 0
