import json
import os
from datetime import datetime, timezone

import pytest
from conftest import FakeRunner, backup_rules

import backup
import expire_backups
from ops_common import OpsError

T0 = datetime(2030, 1, 2, 3, 4, 5, tzinfo=timezone.utc)
LATER = datetime(2030, 3, 1, tzinfo=timezone.utc)  # after a 30 day retention


@pytest.fixture
def root(allow_tmp, backup_kwargs, out_dir):
    backup.run_backup(runner=FakeRunner(backup_rules()), now=lambda: T0, **backup_kwargs)  # expires 2030-02-01
    (out_dir / "unrelated").mkdir()
    return out_dir


def test_dry_run_lists_expired_and_deletes_nothing(root):
    res = expire_backups.run(str(root), False, False, now=lambda: LATER)
    assert res["expired"] == ["rfbackup_20300102T030405Z"] and res["deleted"] == []
    assert (root / "rfbackup_20300102T030405Z").is_dir()


def test_unexpired_set_is_kept(root):
    res = expire_backups.run(str(root), True, True, now=lambda: datetime(2030, 1, 10, tzinfo=timezone.utc))
    assert res["valid"] == ["rfbackup_20300102T030405Z"] and res["deleted"] == []


def test_delete_needs_acknowledgement(root):
    with pytest.raises(OpsError, match="i-understand-destructive"):
        expire_backups.run(str(root), True, False, now=lambda: LATER)
    assert (root / "rfbackup_20300102T030405Z").is_dir()


def test_delete_removes_only_expired_backup_sets(root):
    res = expire_backups.run(str(root), True, True, now=lambda: LATER)
    assert res["deleted"] == ["rfbackup_20300102T030405Z"]
    assert not (root / "rfbackup_20300102T030405Z").exists() and (root / "unrelated").is_dir()


def test_unreadable_manifest_is_reported_never_deleted(root):
    (root / "rfbackup_20300102T030405Z" / "manifest.json").write_text("{not json")
    res = expire_backups.run(str(root), True, True, now=lambda: LATER)
    assert res["unreadable"] == ["rfbackup_20300102T030405Z"] and res["deleted"] == []
    assert (root / "rfbackup_20300102T030405Z").is_dir()


def test_symlinked_set_is_never_followed(root, tmp_path):
    target = tmp_path / "elsewhere"
    target.mkdir()
    (target / "manifest.json").write_text(json.dumps({"expires_utc": "2000-01-01T00:00:00+00:00"}))
    os.symlink(target, root / "rfbackup_20200101T000000Z")
    res = expire_backups.run(str(root), True, True, now=lambda: LATER)
    assert "rfbackup_20200101T000000Z" not in res["deleted"] and target.is_dir()


def test_repository_root_is_refused():
    with pytest.raises(OpsError, match="inside the repository"):
        expire_backups.run(str(expire_backups.__file__).rsplit("/", 1)[0], True, True)


def test_cli_exit_codes(root, capsys):
    assert expire_backups.main(["--backup-root", str(root), "--delete"]) == 2
    assert "REFUSED" in capsys.readouterr().out
