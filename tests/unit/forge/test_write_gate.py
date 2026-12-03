"""TASK-41, ADR-22: the write capability registration gate refuses unless T09, T12, T13, T14, T16, T17 and T22 are
VERIFIED with a run URL in docs/evidence/status_overrides.csv."""
import re
from pathlib import Path

import pytest

from relayforge.forge.write_gate import (
    REQUIRED_TESTS,
    REQUIRED_TESTS_SHA256,
    WriteGateClosed,
    check_write_gate,
    require_open,
    required_digest,
)

REPO = Path(__file__).resolve().parents[3]
RUN = "https://github.com/example-org/relayforge/actions/runs/123456789"


def write(tmp_path: Path, rows: list[tuple[str, str, str]], header: str = "ID,status,evidence") -> Path:
    path = tmp_path / "status_overrides.csv"
    path.write_text("\n".join([header, *(",".join(r) for r in rows)]) + "\n", encoding="utf-8")
    return path


def all_verified(**changes: tuple[str, str]) -> list[tuple[str, str, str]]:
    return [(t, *changes.get(t, ("VERIFIED", RUN))) for t in REQUIRED_TESTS]


def test_the_required_list_is_the_adr_22_list_and_matches_its_pinned_digest() -> None:
    adr = (REPO / "docs" / "ADR.md").read_text(encoding="utf-8")
    sentence = re.search(r"not registered in any deployment until (.*?) are VERIFIED", adr)
    assert sentence is not None
    in_adr = tuple(re.findall(r"T\d\d", sentence.group(1)))
    assert in_adr == REQUIRED_TESTS
    assert required_digest() == REQUIRED_TESTS_SHA256


def test_the_gate_is_closed_for_the_evidence_file_of_this_checkout() -> None:
    result = check_write_gate(REPO / "docs" / "evidence" / "status_overrides.csv")
    assert not result.is_open
    assert result.verified == ()
    assert {r.split(":")[0] for r in result.reasons} == set(REQUIRED_TESTS)
    with pytest.raises(WriteGateClosed):
        require_open(REPO / "docs" / "evidence" / "status_overrides.csv")


def test_the_gate_opens_only_when_every_required_row_is_verified_with_a_run_url(tmp_path: Path) -> None:
    result = require_open(write(tmp_path, all_verified()))
    assert result.is_open and result.verified == REQUIRED_TESTS and result.reasons == ()


@pytest.mark.parametrize("missing", REQUIRED_TESTS)
def test_one_missing_row_closes_the_gate(tmp_path: Path, missing: str) -> None:
    rows = [r for r in all_verified() if r[0] != missing]
    result = check_write_gate(write(tmp_path, rows))
    assert not result.is_open and result.reasons == (f"{missing}: no evidence row",)


@pytest.mark.parametrize("status", ["IN_PROGRESS", "NOT_STARTED", "FAILED", "BLOCKED", "DEFERRED", "verified", ""])
def test_any_status_but_verified_closes_the_gate(tmp_path: Path, status: str) -> None:
    result = check_write_gate(write(tmp_path, all_verified(T13=(status, RUN))))
    assert not result.is_open and result.reasons[0].startswith("T13:")


@pytest.mark.parametrize(
    "evidence",
    ["", "docs/evidence/t12.md", "https://example.com/actions/runs/1", "https://github.com/o/r/actions/runs/abc",
     "http://github.com/o/r/actions/runs/1", "https://github.com/o/r/pull/3"],
)
def test_verified_without_a_run_url_closes_the_gate(tmp_path: Path, evidence: str) -> None:
    result = check_write_gate(write(tmp_path, all_verified(T22=("VERIFIED", evidence))))
    assert not result.is_open and result.reasons == ("T22: VERIFIED without a GitHub Actions run URL",)


def test_the_traceability_evidence_shape_is_accepted_when_it_starts_with_the_run_url(tmp_path: Path) -> None:
    sha = "a" * 40
    rows = all_verified(T09=("VERIFIED", f"{RUN}|{sha}|ci-security|T09"))
    assert check_write_gate(write(tmp_path, rows)).is_open


def test_a_duplicate_row_closes_the_gate_even_when_one_row_is_verified(tmp_path: Path) -> None:
    rows = [*all_verified(), ("T12", "FAILED", RUN)]
    result = check_write_gate(write(tmp_path, rows))
    assert not result.is_open and result.reasons == ("T12: more than one evidence row",)


def test_other_rows_do_not_open_the_gate(tmp_path: Path) -> None:
    rows = [("DATA-RLS-03", "VERIFIED", RUN), ("T10", "VERIFIED", RUN)]
    assert not check_write_gate(write(tmp_path, rows)).is_open


def test_a_missing_unreadable_or_malformed_file_closes_the_gate(tmp_path: Path) -> None:
    assert not check_write_gate(None).is_open
    assert not check_write_gate(tmp_path / "absent.csv").is_open
    assert not check_write_gate(tmp_path).is_open  # a directory
    bad = write(tmp_path, all_verified(), header="id,state,link")
    assert check_write_gate(bad).reasons == ("the evidence file does not have the columns ID,status,evidence",)


def test_a_shortened_required_list_is_refused_even_with_complete_evidence(tmp_path: Path) -> None:
    path = write(tmp_path, all_verified())
    result = check_write_gate(path, required=REQUIRED_TESTS[:-1])
    assert not result.is_open and "pinned digest" in result.reasons[0]
