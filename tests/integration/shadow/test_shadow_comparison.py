"""Deterministic shadow comparison against the real baseline script output (T03, T16, TASK-27).

The expected relation between baseline and candidate comes from an independent reference classification written
in this file from the data files, not from the generator's planted list and not from compute.*. The baseline
ignores currency (documented in examples/financial-reconciliation/README.md), so it is NOT the ground truth:
the report must show where it disagrees with the currency-aware candidate.
"""

from __future__ import annotations

import csv
import json
import uuid
from collections import defaultdict
from dataclasses import replace
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

import psycopg
import pytest
from shadowutil import (
    ALL_CAPS,
    CTX,
    EXAMPLE_FORMAT,
    FILE_CAP,
    LEDGER,
    MATCH_CAP,
    SETTLEMENT,
    SQL_CAP,
    TENANT,
    Env,
    allow_rules,
    build_registry,
    make_spec,
    run_baseline,
)

from relayforge.application.shadow import run_shadow
from relayforge.domain.ids import CapabilityId
from relayforge.domain.values import CredentialClass, EffectClass, RunMode
from relayforge.forge.errors import ForgeError, Rejected
from relayforge.forge.registry import ReadAuthorization
from relayforge.worker.activities.shadow import ShadowActivities, ShadowInput, shadow_activity_functions

NOW = datetime(2026, 12, 2, 9, 0, tzinfo=UTC)


def clock() -> Any:
    return NOW


def reference_classes(settlement: Path, ledger: Path) -> dict[str, str]:
    """Independent oracle: classify every key with plain dict logic over the data files."""
    def load(p: Path) -> dict[str, list[tuple[Decimal, str]]]:
        out: dict[str, list[tuple[Decimal, str]]] = defaultdict(list)
        with p.open(newline="") as f:
            for r in csv.DictReader(f):
                out[r["trade_ref"]].append((Decimal(r["amount"]), r["currency"]))
        return out

    s, ledg = load(settlement), load(ledger)
    result: dict[str, str] = {}
    for k in set(s) | set(ledg):
        a, b = s.get(k, []), ledg.get(k, [])
        if len(a) > 1 and len(b) > 1:
            result[k] = "duplicate_in_both"
        elif len(a) > 1:
            result[k] = "duplicate_in_left"
        elif len(b) > 1:
            result[k] = "duplicate_in_right"
        elif not a:
            result[k] = "missing_in_left"
        elif not b:
            result[k] = "missing_in_right"
        elif a[0][1] != b[0][1]:
            result[k] = "currency_mismatch"
        elif a[0][0] != b[0][0]:
            result[k] = "amount_mismatch"
        else:
            result[k] = "matched"
    return result


async def shadow(env: Env, work: Path, **kw: Any) -> dict[str, Any]:
    reg, _ = build_registry(env, work)
    auth = ReadAuthorization(RunMode.SHADOW, ALL_CAPS)

    async def read(call):  # type: ignore[no-untyped-def]
        return await reg.read(CTX, call, auth)

    spec = kw.pop("spec", None) or make_spec()
    return (await run_shadow(spec, read, clock, write_capabilities_registered=0, read_errors=(ForgeError,))).to_dict()


async def test_measured_comparison_on_the_example_dataset(env: Env, work: Path) -> None:
    rep = await shadow(env, work)
    ref = reference_classes(work / SETTLEMENT, work / LEDGER)
    base = json.loads((work / "baseline_result.json").read_text())

    assert rep["outcome"] == "DISAGREEMENT" and rep["reason_codes"] == []
    snap = rep["snapshot"]
    assert snap["same_snapshot"] is True
    assert snap["left_sha256"] == snap["baseline_left_sha256"] == base["inputs"]["settlement"]["sha256"]
    assert snap["right_snapshot_sha256"] == snap["baseline_right_sha256"] == base["inputs"]["ledger"]["sha256"]
    assert snap["right_snapshot_content_sha256"] == snap["right_query_content_sha256"]

    # Candidate counts equal the independent reference classification, per class and in total.
    expected = defaultdict(int)
    for c in ref.values():
        expected[c] += 1
    cc = rep["candidate_counts"]
    assert {k: cc[k] for k in expected} == dict(expected)
    assert cc["keys"] == len(ref) and cc["records_classified"] == cc["left_records"] + cc["right_records"]

    # The baseline ignores currency, so it disagrees exactly where the currency differs.
    currency_keys = sorted(k for k, c in ref.items() if c == "currency_mismatch")
    assert currency_keys, "the example dataset plants currency mismatches"
    assert [d["key"] for d in rep["disagreements"]] == currency_keys
    assert {d["reason"] for d in rep["disagreements"]} == {"CATEGORY_DIFFERS"}
    assert {d["candidate"] for d in rep["disagreements"]} == {"currency_mismatch"}
    assert rep["agreed_keys"] + len(currency_keys) == rep["compared_keys"] == len(ref)
    assert rep["write_capabilities_registered"] == 0
    print("MEASURED shadow comparison:", json.dumps({
        "outcome": rep["outcome"], "compared_keys": rep["compared_keys"], "agreed_keys": rep["agreed_keys"],
        "disagreements": len(rep["disagreements"]), "baseline_counts": rep["baseline_counts"],
        "candidate_counts": rep["candidate_counts"], "content_sha256": rep["content_sha256"]}, sort_keys=True))


async def test_report_is_deterministic(env: Env, work: Path) -> None:
    a, b = await shadow(env, work), await shadow(env, work)
    assert a == b and a["content_sha256"] == b["content_sha256"]
    ordered = [d["key"] for d in a["disagreements"]]
    assert ordered == sorted(ordered)


async def test_a_baseline_that_agrees_gives_agreement_and_it_is_not_called_a_pass(env: Env, work: Path) -> None:
    # Put the candidate's currency view on the same footing: both sides hold the same currency in the files and
    # the ledger. The rows come from the example data with every settlement currency set to the ledger's.
    ledger = {r["trade_ref"]: r["currency"] for r in csv.DictReader((work / LEDGER).open(newline=""))}
    rows = list(csv.DictReader((work / SETTLEMENT).open(newline="")))
    for r in rows:
        r["currency"] = ledger.get(r["trade_ref"], r["currency"])
    with (work / SETTLEMENT).open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]), lineterminator="\n")
        w.writeheader()
        w.writerows(rows)
    run_baseline(work)
    rep = await shadow(env, work)
    assert rep["outcome"] == "AGREEMENT" and rep["disagreements"] == []
    assert rep["agreement_is_not_correctness"] is True
    assert "PASS" not in json.dumps(rep)


async def test_settlement_file_that_differs_from_the_baseline_input_is_inconclusive(env: Env, work: Path) -> None:
    (work / SETTLEMENT).write_text((work / SETTLEMENT).read_text() + "SYN-T-999999,SYN-CUST-0001,2026-12-01,1.00,USD\n")
    rep = await shadow(env, work)
    assert rep["outcome"] == "INCONCLUSIVE" and rep["reason_codes"] == ["IC-01"]
    assert rep["candidate_counts"] is None and rep["disagreements"] == []
    assert rep["snapshot"]["same_snapshot"] is False


async def test_a_different_file_of_the_same_rows_is_a_different_snapshot(env: Env, work: Path) -> None:
    # The .psv holds the same rows with another delimiter: different bytes, so a different snapshot checksum.
    rep = await shadow(env, work, spec=make_spec(left_file="settlement_2026-12-01.psv"))
    assert rep["outcome"] == "INCONCLUSIVE" and rep["reason_codes"] == ["IC-01"]


async def test_operational_record_revised_after_the_snapshot_is_inconclusive(env: Env, work: Path) -> None:
    with psycopg.connect(env.admin_dsn, autocommit=True) as c:  # the demo helper db/revise_amount.sql
        c.execute("UPDATE ledger_entries SET amount = 1234.56, revision = revision + 1 WHERE trade_ref = 'SYN-T-000001'")
    rep = await shadow(env, work)
    assert rep["outcome"] == "INCONCLUSIVE" and rep["reason_codes"] == ["IC-02"]
    assert rep["snapshot"]["right_snapshot_content_sha256"] != rep["snapshot"]["right_query_content_sha256"]
    assert rep["candidate_counts"] is None


async def test_unmapped_baseline_category_is_inconclusive(env: Env, work: Path) -> None:
    fmt = replace(EXAMPLE_FORMAT, category_map={k: v for k, v in EXAMPLE_FORMAT.category_map.items()
                                                if k != "amount_mismatch"})
    rep = await shadow(env, work, spec=make_spec(fmt=fmt))
    assert rep["outcome"] == "INCONCLUSIVE" and rep["reason_codes"] == ["UNKNOWN_BASELINE_CATEGORY"]


async def test_missing_baseline_output_is_inconclusive_not_fabricated(env: Env, work: Path) -> None:
    (work / "baseline_result.json").unlink()
    rep = await shadow(env, work)
    assert rep["outcome"] == "INCONCLUSIVE" and rep["reason_codes"] == ["REJECTED"]


async def test_denied_read_is_inconclusive(env: Env, work: Path) -> None:
    reg, _ = build_registry(env, work)
    for withheld in (FILE_CAP, SQL_CAP, MATCH_CAP):
        auth = ReadAuthorization(RunMode.SHADOW, ALL_CAPS - {withheld})

        async def read(call, auth=auth):  # type: ignore[no-untyped-def]
            return await reg.read(CTX, call, auth)

        rep = (await run_shadow(make_spec(), read, clock, read_errors=(ForgeError,))).to_dict()
        assert rep["outcome"] == "INCONCLUSIVE" and rep["reason_codes"] == ["POLICY_DENIED"]


# ------------------------------------------------------------------------------------------ T16 and the activity

class Providers:
    def __init__(self, spec: Any, grants: frozenset[CapabilityId]) -> None:
        self.spec, self.grants = spec, grants

    async def specs(self, ctx: Any, ref: str) -> Any:
        return self.spec

    async def granted(self, ctx: Any, ref: str) -> frozenset[CapabilityId]:
        return self.grants


async def test_activity_runs_in_shadow_mode_with_zero_write_capabilities(env: Env, work: Path) -> None:
    reg, privacy = build_registry(env, work, rules=allow_rules(modes=frozenset({RunMode.SHADOW})))
    p = Providers(make_spec(), ALL_CAPS)
    act = ShadowActivities(reg, p.specs, p.granted, clock)
    out = await act.run(ShadowInput(str(TENANT), "spec-1", "req-1", str(CTX.principal_id)))
    assert out["outcome"] == "DISAGREEMENT" and out["write_capabilities_registered"] == 0
    assert privacy.calls == 5  # baseline, settlement, snapshot, SQL and compute: every read was filtered
    assert [f.__name__ for f in shadow_activity_functions(act)] == ["run_comparison"]
    json.dumps(out)  # the result is plain JSON, so Temporal can carry it


async def test_the_activity_cannot_be_moved_out_of_shadow_mode(env: Env, work: Path) -> None:
    # Policy allows these reads only in LIVE mode. The activity fixes the mode to SHADOW, so it is denied.
    reg, _ = build_registry(env, work, rules=allow_rules(modes=frozenset({RunMode.LIVE})))
    p = Providers(make_spec(), ALL_CAPS)
    out = await ShadowActivities(reg, p.specs, p.granted, clock).run(ShadowInput(str(TENANT), "spec-1", "req-1", str(CTX.principal_id)))
    assert out["outcome"] == "INCONCLUSIVE" and out["reason_codes"] == ["POLICY_DENIED"]


async def test_no_write_capability_can_be_registered_or_reached(env: Env, work: Path) -> None:
    reg, _ = build_registry(env, work)
    d = reg.descriptors(CTX)
    assert {x.effect_class for x in d} == {EffectClass.READ} and {x.credential_class for x in d} == {CredentialClass.READ}
    write = replace(d[0], capability_id=CapabilityId(uuid.uuid4()), effect_class=EffectClass.WRITE,
                    credential_class=CredentialClass.WRITE, verification_capability_id=FILE_CAP)
    with pytest.raises(Rejected):
        reg.register(TENANT, write, object(), "x:y")  # type: ignore[arg-type]
    # Every shadow read is a SELECT on the read-only role: a write with the same credential fails at the database.
    with psycopg.connect(
        host=env.pg_host, port=env.pg_port, dbname=env.dbname, user=env.reader, password=env.reader_password,
        sslmode="prefer",
    ) as c:
        with pytest.raises(psycopg.Error):
            c.execute("UPDATE ledger_entries SET amount = 0")


async def test_a_shadow_run_changes_nothing_in_the_database(env: Env, work: Path) -> None:
    q = "SELECT count(*), coalesce(sum(amount), 0), coalesce(sum(revision), 0) FROM ledger_entries"
    with psycopg.connect(env.admin_dsn) as c:
        before = c.execute(q).fetchone()
    await shadow(env, work)
    with psycopg.connect(env.admin_dsn) as c:
        assert c.execute(q).fetchone() == before
