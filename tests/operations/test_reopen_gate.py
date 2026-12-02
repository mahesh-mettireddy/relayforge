import json
from datetime import datetime, timezone

import pytest
from conftest import FakeRunner, backup_rules

import backup
import reopen_gate
from ops_common import OpsError, sha256_file

T0 = datetime(2030, 1, 2, 3, 4, 5, tzinfo=timezone.utc)
LATER = datetime(2030, 1, 3, tzinfo=timezone.utc)


@pytest.fixture
def setup(allow_tmp, backup_kwargs, tmp_path):
    d = backup.run_backup(runner=FakeRunner(backup_rules()), now=lambda: T0, **backup_kwargs)
    report = tmp_path / "report.md"
    bid = sha256_file(d / "manifest.json")
    report.write_text(json.dumps({"backup_id": bid, "target_db": "rf_restore_1", "queries_run": ["outbox_pending"],
                                  "unresolved_items": []}))
    auth = {
        "scope": reopen_gate.SCOPE, "backup_id": bid, "target_db": "rf_restore_1",
        "reconciliation_report": str(report), "reconciliation_report_sha256": sha256_file(report),
        "unresolved_items_acknowledged": True, "authorized_by": "operator-1", "authorized_at": LATER.isoformat(),
    }
    f = tmp_path / "auth.json"
    f.write_text(json.dumps(auth))
    return d, f, auth, report


def check(setup, **over):
    d, f, _, _ = setup
    reopen_gate.check_authorization(str(f), str(d), over.get("target", "rf_restore_1"), now=lambda: LATER)


def rewrite(setup, **changes):
    d, f, auth, _ = setup
    auth = {**auth, **changes}
    f.write_text(json.dumps(auth))


def test_valid_authorization_passes(setup):
    check(setup)


def test_missing_file_refuses(setup, tmp_path):
    d, _, _, _ = setup
    with pytest.raises(OpsError, match="no authorization file"):
        reopen_gate.check_authorization(str(tmp_path / "none.json"), str(d), "rf_restore_1")


@pytest.mark.parametrize("field", list(reopen_gate.REQUIRED))
def test_each_field_is_required(setup, field):
    d, f, auth, _ = setup
    auth.pop(field)
    f.write_text(json.dumps(auth))
    with pytest.raises(OpsError, match="missing"):
        check(setup)


def test_wrong_scope(setup):
    rewrite(setup, scope="reopen")
    with pytest.raises(OpsError, match="scope"):
        check(setup)


def test_unresolved_not_acknowledged(setup):
    rewrite(setup, unresolved_items_acknowledged="yes")
    with pytest.raises(OpsError, match="acknowledged"):
        check(setup)


def test_wrong_backup_or_target(setup):
    rewrite(setup, backup_id="0" * 64)
    with pytest.raises(OpsError, match="backup_id"):
        check(setup)
    rewrite(setup, backup_id=sha256_file(setup[0] / "manifest.json"))
    with pytest.raises(OpsError, match="target_db"):
        check(setup, target="other_db")


def test_report_must_exist_and_stay_unchanged(setup):
    setup[3].write_text("edited after authorization\n")
    with pytest.raises(OpsError, match="changed after"):
        check(setup)
    setup[3].unlink()
    with pytest.raises(OpsError, match="not found"):
        check(setup)


@pytest.mark.parametrize("content", [
    "", "plain text report\n", "[]", '{"queries_run": [], "unresolved_items": [], "backup_id": "x", "target_db": "t"}',
    '{"queries_run": ["a"], "backup_id": "x", "target_db": "rf_restore_1"}',
])
def test_report_structure_is_validated(setup, content):
    d, f, auth, report = setup
    report.write_text(content)
    rewrite(setup, reconciliation_report_sha256=sha256_file(report))
    with pytest.raises(OpsError, match="report"):
        check(setup)


def test_report_must_name_this_backup_and_database(setup):
    d, f, auth, report = setup
    report.write_text(json.dumps({"backup_id": "0" * 64, "target_db": "rf_restore_1", "queries_run": ["a"],
                                  "unresolved_items": []}))
    rewrite(setup, reconciliation_report_sha256=sha256_file(report))
    with pytest.raises(OpsError, match="different backup"):
        check(setup)


def test_cli_says_it_is_advisory(setup, capsys):
    d, f, _, _ = setup
    reopen_gate.main(["--authorization", str(f), "--backup-dir", str(d), "--target-db", "rf_restore_1"])
    out = capsys.readouterr().out
    assert "NOT AUTHORIZED" in out or "ADVISORY" in out and "does not exist" in out


def test_time_rules(setup):
    rewrite(setup, authorized_at="2030-01-01T00:00:00+00:00")
    with pytest.raises(OpsError, match="before the backup"):
        check(setup)
    rewrite(setup, authorized_at="2031-01-01T00:00:00+00:00")
    with pytest.raises(OpsError, match="future"):
        check(setup)
    rewrite(setup, authorized_at="2030-01-03T00:00:00")
    with pytest.raises(OpsError, match="UTC offset"):
        check(setup)


def test_cli_exit_codes(setup, capsys):
    d, f, _, _ = setup
    assert reopen_gate.main(["--authorization", str(f.with_name("x.json")), "--backup-dir", str(d), "--target-db", "a"]) == 2
    assert "NOT AUTHORIZED" in capsys.readouterr().out
