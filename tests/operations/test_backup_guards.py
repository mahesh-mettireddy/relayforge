import json
import pathlib
from datetime import UTC, datetime

import backup
import ops_common
import pytest
from conftest import EPHEMERAL_PW, EPHEMERAL_PW2, KEY_TEXT, PGPASS_TEXT, ROOT, FakeRunner, backup_rules
from ops_common import OpsError, sha256_file

FIXED = datetime(2030, 1, 2, 3, 4, 5, tzinfo=UTC)


def do_backup(kwargs, runner=None, **over):
    runner = runner or FakeRunner(backup_rules())
    kw = {**kwargs, **over}
    return backup.run_backup(runner=runner, now=lambda: FIXED, **kw), runner


@pytest.mark.parametrize("role", ["rf_admin", "rf_api", "rf_worker", "rf_relay", "rf_grader", "postgres", "RF_ADMIN"])
def test_refuses_owner_and_service_roles(allow_tmp, backup_kwargs, role):
    runner = FakeRunner(backup_rules())
    with pytest.raises(OpsError, match="must not be used"):
        backup.run_backup(runner=runner, **{**backup_kwargs, "user": role})
    assert runner.calls == []


def test_refuses_temporal_user_that_is_owner(allow_tmp, backup_kwargs):
    with pytest.raises(OpsError, match="must not be used"):
        backup.run_backup(runner=FakeRunner(), **{**backup_kwargs, "temporal_user": "rf_admin"})


def test_refuses_role_that_owns_objects(allow_tmp, backup_kwargs):
    with pytest.raises(OpsError, match="owns 3 objects"):
        do_backup(backup_kwargs, FakeRunner(backup_rules(owned="3")))


def test_refuses_superuser(allow_tmp, backup_kwargs):
    with pytest.raises(OpsError, match="superuser"):
        do_backup(backup_kwargs, FakeRunner(backup_rules(sup="t")))


def test_refuses_app_role_without_bypassrls(allow_tmp, backup_kwargs):
    with pytest.raises(OpsError, match="BYPASSRLS"):
        do_backup(backup_kwargs, FakeRunner(backup_rules(bypass="f")))


def test_refuses_repo_output_dir(allow_tmp, backup_kwargs):
    with pytest.raises(OpsError, match="inside the repository"):
        do_backup(backup_kwargs, out_dir=str(ROOT / "docs"))


def test_refuses_git_work_tree_elsewhere(allow_tmp, backup_kwargs, tmp_path):
    other = tmp_path / "other"
    (other / ".git").mkdir(parents=True)
    with pytest.raises(OpsError, match="git work tree"):
        do_backup(backup_kwargs, out_dir=str(other))


def test_refuses_tmp_path_without_test_override(backup_kwargs):
    # no allow_tmp fixture: the real ephemeral check applies and pytest's tmp_path is under /tmp
    if not str(pathlib.Path(backup_kwargs["out_dir"]).resolve()).startswith("/tmp"):  # noqa: S108  # detecting pytest tmp_path location, nothing is written
        pytest.skip("tmp_path is not under /tmp on this machine")
    with pytest.raises(OpsError, match="ephemeral"):
        do_backup(backup_kwargs)


def test_refuses_tmpfs_mount(allow_tmp, backup_kwargs, monkeypatch):
    out = str(pathlib.Path(backup_kwargs["out_dir"]).resolve())
    monkeypatch.setattr(ops_common, "read_mounts", lambda: f"tmpfs {out} tmpfs rw 0 0\n/dev/sda1 / ext4 rw 0 0\n")
    with pytest.raises(OpsError, match="tmpfs mount"):
        do_backup(backup_kwargs)


def test_allows_disk_mount_below_tmpfs_root(allow_tmp, backup_kwargs, monkeypatch):
    out = str(pathlib.Path(backup_kwargs["out_dir"]).resolve())
    monkeypatch.setattr(ops_common, "read_mounts", lambda: f"tmpfs / tmpfs rw 0 0\n/dev/sdb1 {out} ext4 rw 0 0\n")
    d, _ = do_backup(backup_kwargs)
    assert d.is_dir()


def test_refuses_overwrite(allow_tmp, backup_kwargs):
    d, _ = do_backup(backup_kwargs)
    before = (d / "manifest.json").read_bytes()
    with pytest.raises(OpsError, match="never overwritten"):
        do_backup(backup_kwargs)
    assert (d / "manifest.json").read_bytes() == before


def test_requires_explicit_databases(allow_tmp, backup_kwargs):
    with pytest.raises(OpsError, match="explicitly"):
        do_backup(backup_kwargs, databases=[])


@pytest.mark.parametrize("spec", ["relayforge", "other=relayforge", "app=x; DROP DATABASE y", "app=a-b"])
def test_rejects_bad_database_specs(allow_tmp, backup_kwargs, spec):
    with pytest.raises(OpsError):
        do_backup(backup_kwargs, databases=[spec])


def test_refuses_duplicate_kind(allow_tmp, backup_kwargs):
    with pytest.raises(OpsError, match="twice"):
        do_backup(backup_kwargs, databases=["app=a", "app=b"])


def test_key_file_must_be_private(allow_tmp, backup_kwargs, key_file):
    key_file.chmod(0o644)
    with pytest.raises(OpsError, match="must not be readable"):
        do_backup(backup_kwargs)


def test_key_file_must_be_long_enough(allow_tmp, backup_kwargs, key_file):
    key_file.write_text("short")
    with pytest.raises(OpsError, match="shorter than 32"):
        do_backup(backup_kwargs)


def test_key_file_not_in_output_dir(allow_tmp, backup_kwargs, out_dir):
    k = out_dir / "k.key"
    k.write_text(KEY_TEXT)
    k.chmod(0o600)
    with pytest.raises(OpsError, match="output directory"):
        do_backup(backup_kwargs, key_file=str(k))


def test_unencrypted_is_not_supported(allow_tmp, backup_kwargs):
    with pytest.raises(OpsError, match="Unencrypted"):
        do_backup(backup_kwargs, key_file=None)


def test_retention_must_be_given(allow_tmp, backup_kwargs):
    with pytest.raises(OpsError, match="retention"):
        do_backup(backup_kwargs, retention_days=0)


def test_manifest_content_and_checksums(allow_tmp, backup_kwargs):
    runner = FakeRunner(backup_rules())
    d, _ = do_backup(backup_kwargs, runner)
    m = json.loads((d / "manifest.json").read_text())
    assert m["app_version"] == "1.2.3" and m["temporal_version"] == "1.26.2"
    assert m["alembic_version"] == "0003_rls_roles_grants"
    assert m["tenant_row_counts"] == {"tenants": {"t1": 1}, "runs": {"t1": 4}}
    assert m["watermarks"]["outbox_max_ordinal"] == {"all": "9"}
    assert m["retention_days"] == 30 and m["expires_utc"].startswith("2030-02-01")
    entry = m["databases"][0]
    assert entry["cipher"] == ops_common.CIPHER_OPENSSL
    assert entry["sha256_ciphertext"] == sha256_file(d / "app.dump.enc")
    assert entry["sha256_plaintext"] != entry["sha256_ciphertext"]
    assert (d / "manifest.json.sha256").read_text().split()[0] == sha256_file(d / "manifest.json")
    assert sorted(p.name for p in d.iterdir()) == ["app.dump.enc", "manifest.json", "manifest.json.hmac", "manifest.json.sha256"]
    assert (d.stat().st_mode & 0o777) == 0o700
    assert ((d / "app.dump.enc").stat().st_mode & 0o777) == 0o600


def test_dump_uses_custom_format_and_never_the_row_security_flag(allow_tmp, backup_kwargs):
    d, runner = do_backup(backup_kwargs)
    dump = next(c for c in runner.calls if c[0][0] == "pg_dump" and "--format=custom" in c[0])
    assert "--enable-row-security" not in dump[0]
    assert "--no-password" in dump[0]


def test_all_three_databases(allow_tmp, backup_kwargs):
    runner = FakeRunner(backup_rules())
    d, _ = do_backup(backup_kwargs, runner, databases=["temporal=t1", "app=a1", "temporal_visibility=t2"])
    kinds = [e["kind"] for e in json.loads((d / "manifest.json").read_text())["databases"]]
    assert kinds == ["app", "temporal", "temporal_visibility"]


def test_failed_dump_removes_partial_set_and_redacts_error(allow_tmp, backup_kwargs, out_dir):
    runner = FakeRunner(backup_rules(), pg_dump_rc=1, pg_dump_stderr=f"FATAL password={EPHEMERAL_PW} rejected")
    with pytest.raises(OpsError) as e:
        do_backup(backup_kwargs, runner)
    assert EPHEMERAL_PW not in str(e.value)
    assert list(out_dir.iterdir()) == []


def test_no_secret_in_argv_manifest_or_output(allow_tmp, backup_kwargs, tmp_path, capsys):
    pgpass = tmp_path / "pgpass"
    pgpass.write_text(PGPASS_TEXT)
    d, runner = do_backup({**backup_kwargs, "pgpassfile": str(pgpass)})
    backup.emit(f"backup written to {d}")
    blob = json.dumps(runner.calls) + (d / "manifest.json").read_text() + capsys.readouterr().out
    for secret in (KEY_TEXT, EPHEMERAL_PW):
        assert secret not in blob
    assert all(c[1].get("PGPASSFILE") == str(pgpass) for c in runner.calls if c[0][0] in ("psql", "pg_dump") and "--version" not in c[0])
    assert not any(a.startswith("--password") for c in runner.calls for a in c[0])


def test_emit_redacts_secrets(capsys):
    ops_common.emit(f"connect postgres://rf:{EPHEMERAL_PW}@db/x password={EPHEMERAL_PW2} token: zzz")
    out = capsys.readouterr().out
    assert EPHEMERAL_PW not in out and EPHEMERAL_PW2 not in out


def test_cli_refusal_exit_code_and_message(allow_tmp, capsys, tmp_path, key_file):
    rc = backup.main(["--out-dir", str(ROOT), "--key-file", str(key_file), "--database", "app=x", "--host", "h",
                      "--user", "rf_backup", "--retention-days", "30", "--app-version", "1", "--temporal-version", "1"])
    assert rc == 2
    assert "REFUSED" in capsys.readouterr().out


def test_alembic_chain_of_this_repo():
    chain = ops_common.alembic_chain(ROOT / "backend" / "migrations" / "versions")
    assert chain[0] == "0001_tables" and chain[-1] == "0003_rls_roles_grants"


# ---- review round A additions
def test_partial_set_is_refused_unless_flagged_and_is_recorded(allow_tmp, backup_kwargs):
    with pytest.raises(OpsError, match="Missing: temporal, temporal_visibility"):
        do_backup({**backup_kwargs, "partial": False}, FakeRunner(backup_rules()))
    d, _ = do_backup(backup_kwargs)
    m = json.loads((d / "manifest.json").read_text())
    assert m["partial"] is True and m["missing_kinds"] == ["temporal", "temporal_visibility"]


def test_plaintext_dump_is_staged_outside_the_backup_target(allow_tmp, backup_kwargs, out_dir):
    d, runner = do_backup(backup_kwargs)
    pg = next(c[0] for c in runner.calls if c[0][0] == "pg_dump" and "--file" in c[0])
    staged = pathlib.Path(pg[pg.index("--file") + 1])
    assert out_dir.resolve() not in staged.resolve().parents
    assert not staged.exists() and not staged.parent.exists()
    assert not any(p.name.startswith(".") for p in d.iterdir())


def test_staging_dir_inside_backup_target_is_refused(allow_tmp, backup_kwargs, out_dir, monkeypatch):
    monkeypatch.setenv("TMPDIR", str(out_dir))
    monkeypatch.setattr(ops_common.tempfile, "tempdir", None)
    with pytest.raises(OpsError, match="staging directory"):
        do_backup(backup_kwargs)
    assert list(out_dir.iterdir()) == []


def test_counts_are_read_after_the_dump(allow_tmp, backup_kwargs):
    d, runner = do_backup(backup_kwargs)
    order = [("dump" if c[0][0] == "pg_dump" and "--file" in c[0] else "count") for c in runner.calls
             if c[0][0] == "pg_dump" and "--file" in c[0] or (c[0][0] == "psql" and "information_schema.columns" in " ".join(c[0]))]
    assert order[0] == "dump" and "count" in order


@pytest.mark.parametrize("role", ["temporal", "temporal_schema"])
def test_live_temporal_roles_are_refused_for_temporal_dumps(allow_tmp, backup_kwargs, role):
    with pytest.raises(OpsError, match="must not be used"):
        backup.run_backup(runner=FakeRunner(), **{**backup_kwargs, "temporal_user": role})


def test_pgpassfile_must_be_private_and_outside_repo(allow_tmp, backup_kwargs, tmp_path):
    loose = tmp_path / "loose"
    loose.write_text("x")
    loose.chmod(0o644)
    with pytest.raises(OpsError, match="mode"):
        do_backup({**backup_kwargs, "pgpassfile": str(loose)}, FakeRunner(backup_rules()))
    inside = ops_common.REPO_ROOT / "README.md"
    with pytest.raises(OpsError, match="inside the repository"):
        do_backup({**backup_kwargs, "pgpassfile": str(inside)}, FakeRunner(backup_rules()))


def test_manifest_hmac_is_written_and_depends_on_the_key(allow_tmp, backup_kwargs, key_file):
    d, _ = do_backup(backup_kwargs)
    mac = (d / "manifest.json.hmac").read_text().split()[0]
    assert mac == ops_common.manifest_mac(key_file, (d / "manifest.json").read_bytes())
    other = key_file.with_name("other.key")
    other.write_text("OTHER-" + "z" * 40)
    assert mac != ops_common.manifest_mac(other, (d / "manifest.json").read_bytes())
    assert KEY_TEXT not in mac


@pytest.mark.parametrize("text", [
    f"PGPASSWORD={EPHEMERAL_PW} pg_dump", f"ALTER ROLE x PASSWORD '{EPHEMERAL_PW}'", f"openssl enc -pass pass:{EPHEMERAL_PW}",
    f"db:5432:*:rf_backup:{EPHEMERAL_PW}", "-----BEGIN PRIVATE KEY-----\nMIIEvQ\n-----END PRIVATE KEY-----",
])
def test_redact_covers_extra_credential_shapes(text):
    out = ops_common.redact(text)
    assert EPHEMERAL_PW not in out and "MIIEvQ" not in out


def test_subprocess_runner_passes_only_allowlisted_environment(monkeypatch):
    import sys
    for k in ("PGPASSWORD", "PGSERVICE", "PGOPTIONS", "GH_TOKEN"):
        monkeypatch.setenv(k, "ambient-value")
    argv = [sys.executable, "-c", "import os, json; print(json.dumps(sorted(os.environ)))"]
    res = ops_common.SubprocessRunner().run(argv, {"PGPASSFILE": "/x"})
    assert res.returncode == 0, res.stderr
    seen = set(json.loads(res.stdout))
    assert {"PGPASSWORD", "PGSERVICE", "PGOPTIONS", "GH_TOKEN"}.isdisjoint(seen)
    assert "PGPASSFILE" in seen
    assert seen - {"PGPASSFILE"} <= set(ops_common.CHILD_ENV_ALLOWLIST) | {"LC_CTYPE", "SYSTEMROOT"}
