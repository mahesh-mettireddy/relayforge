import json
import pathlib
from datetime import datetime, timezone

import pytest
from conftest import FakeRunner, backup_rules

import backup
import ops_common
import restore
from ops_common import OpsError

T0 = datetime(2030, 1, 2, 3, 4, 5, tzinfo=timezone.utc)


@pytest.fixture
def mig(tmp_path):
    d = tmp_path / "versions"
    d.mkdir()
    (d / "0001_a.py").write_text('revision = "r1"\ndown_revision = None\n')
    (d / "0002_b.py").write_text('revision = "r2"\ndown_revision = "r1"\n')
    return d


@pytest.fixture
def made(allow_tmp, backup_kwargs, mig):
    """A real backup set produced by backup.py with the fake runner (schema revision r2 = head)."""
    r = FakeRunner(backup_rules(alembic="r2"))
    d = backup.run_backup(runner=r, now=lambda: T0, **backup_kwargs)
    return d, mig, r


def restore_rules(objects="0", schemas="0", exists=False, counts=None, rls=None, alembic="r2", server="16.2",
                  extra=("0", "0", "0", "0"), owner_role=("1", "t", "t")):
    counts = counts if counts is not None else [("tenants", "t1", 1), ("runs", "t1", 4)]
    return [
        ("FROM pg_database", [("1",)] if exists else []),
        ("SELECT (SELECT count(*) FROM pg_class", [(objects, schemas)]),
        ("SELECT (SELECT count(*) FROM pg_proc", [extra]),
        ("SELECT (SELECT count(*) FROM pg_roles WHERE rolname", [owner_role]),
        ("SELECT version_num FROM alembic_version", [(alembic,)]),
        ("information_schema.columns k", [(t,) for t in (rls or [])]),
        ("information_schema.columns", [("runs",)]),
        ("UNION ALL SELECT 'runs'", counts),
    ]


def go(made, rules=None, **over):
    d, mig, _ = made
    runner = over.pop("runner", None) or FakeRunner(rules if rules is not None else restore_rules())
    kw = dict(backup_dir=str(d), kind="app", target_db="rf_restore_1", host="db", port="5432", user="rf_restore",
              pgpassfile=None, key_file=str(made[0].parent.parent / "keys" / "backup.key"), destructive_ack=True,
              runner=runner, migrations_dir=mig, now=lambda: T0, allow_unpinned_manifest=True)
    kw.update(over)
    return restore.run_restore(**kw), runner


def no_db_changes(runner):
    return not any("CREATE DATABASE" in s for s in runner.sql_calls()) and not any(c[0][0] == "pg_restore" for c in runner.calls)


def test_requires_destructive_flag(made):
    runner = FakeRunner(restore_rules())
    with pytest.raises(OpsError, match="i-understand-destructive"):
        go(made, runner=runner, destructive_ack=False)
    assert runner.calls == []


@pytest.mark.parametrize("role", ["rf_api", "rf_worker", "rf_relay", "rf_grader", "rf_backup"])
def test_refuses_service_roles(made, role):
    with pytest.raises(OpsError, match="must not be used"):
        go(made, user=role)


def test_refuses_source_database_name(made):
    with pytest.raises(OpsError, match="source database name"):
        go(made, target_db="relayforge")


@pytest.mark.parametrize("name", ["postgres", "template1", "x; drop database y", "a-b"])
def test_refuses_protected_or_bad_target(made, name):
    with pytest.raises(OpsError):
        go(made, target_db=name)


def test_refuses_checksum_mismatch_before_touching_database(made):
    d, _, _ = made
    f = d / "app.dump.enc"
    f.write_bytes(f.read_bytes() + b"x")
    runner = FakeRunner(restore_rules())
    with pytest.raises(OpsError, match="checksum mismatch"):
        go(made, runner=runner)
    assert runner.calls == [] or no_db_changes(runner)


def test_refuses_modified_manifest(made):
    d, _, _ = made
    mp = d / "manifest.json"
    mp.write_text(mp.read_text().replace('"retention_days": 30', '"retention_days": 9999'))
    with pytest.raises(OpsError, match="manifest was modified"):
        go(made)


def test_refuses_manifest_digest_pin_mismatch(made):
    with pytest.raises(OpsError, match="digest differs"):
        go(made, expected_manifest_sha256="0" * 64)


def test_accepts_matching_manifest_digest_pin(made):
    d, _, _ = made
    pin = (d / "manifest.json.sha256").read_text().split()[0]
    res, _ = go(made, expected_manifest_sha256=pin.upper())
    assert res["target_db"] == "rf_restore_1"


def test_refuses_expired_backup(made):
    with pytest.raises(OpsError, match="expired"):
        go(made, now=lambda: datetime(2031, 1, 1, tzinfo=timezone.utc))


def test_refuses_non_empty_existing_database(made):
    runner = FakeRunner(restore_rules(exists=True, objects="12"))
    with pytest.raises(OpsError, match="not empty"):
        go(made, runner=runner)
    assert no_db_changes(runner)


def test_refuses_database_with_extra_schema(made):
    runner = FakeRunner(restore_rules(exists=True, schemas="1"))
    with pytest.raises(OpsError, match="not empty"):
        go(made, runner=runner)


def test_accepts_existing_empty_database_without_creating_it(made):
    res, runner = go(made, rules=restore_rules(exists=True))
    assert not any("CREATE DATABASE" in s for s in runner.sql_calls())
    assert any(c[0][0] == "pg_restore" for c in runner.calls)


def test_creates_new_database_and_restores(made):
    res, runner = go(made)
    assert any('CREATE DATABASE "rf_restore_1"' in s for s in runner.sql_calls())
    pr = next(c[0] for c in runner.calls if c[0][0] == "pg_restore")
    assert "--exit-on-error" in pr and pr[pr.index("--dbname") + 1] == "rf_restore_1"
    assert "--clean" not in pr, "restore must never drop objects in an existing database"
    assert res["count_mismatches"] == [] and res["rls_gaps"] == []


def test_decrypts_with_key_and_removes_plaintext(made):
    d, _, _ = made
    res, runner = go(made)
    ssl = next(c[0] for c in runner.calls if c[0][0] == "openssl")
    assert "-d" in ssl and any(a.startswith("file:") for a in ssl)
    assert [p.name for p in d.iterdir() if p.name.startswith(".")] == []


def test_wrong_key_detected_by_plaintext_checksum(made):
    class Bad(FakeRunner):
        def run(self, argv, env=None):
            r = super().run(argv, env)
            if argv[0] == "openssl":
                open(argv[argv.index("-out") + 1], "ab").write(b"junk")
            return r
    with pytest.raises(OpsError, match="plaintext checksum"):
        go(made, runner=Bad(restore_rules()))


def test_refuses_test_only_cipher_by_default(made):
    d, _, _ = made
    mp = d / "manifest.json"
    m = json.loads(mp.read_text())
    m["databases"][0]["cipher"] = ops_common.CIPHER_TEST_ONLY
    mp.write_text(json.dumps(m))
    (d / "manifest.json.sha256").write_text(f"{ops_common.sha256_file(mp)}  manifest.json\n")
    with pytest.raises(OpsError, match="test-only"):
        go(made)


def test_schema_revision_not_in_chain_is_refused(made, tmp_path):
    other = tmp_path / "v2"
    other.mkdir()
    (other / "a.py").write_text('revision = "x1"\ndown_revision = None\n')
    with pytest.raises(OpsError, match="not in this release"):
        go(made, migrations_dir=other)


def test_older_schema_is_allowed_with_note(made, tmp_path):
    newer = tmp_path / "v3"
    newer.mkdir()
    for n, (r, d) in enumerate([("r1", "None"), ("r2", '"r1"'), ("r3", '"r2"')]):
        (newer / f"{n}.py").write_text(f'revision = "{r}"\ndown_revision = {d}\n')
    res, _ = go(made, migrations_dir=newer)
    assert any("older than head r3" in n for n in res["notes"])


def test_target_server_older_than_source_is_refused(made):
    runner = FakeRunner(restore_rules(), server="14.9")
    with pytest.raises(OpsError, match="older than the source"):
        go(made, runner=runner)


def test_count_mismatch_and_rls_gap_are_reported(made):
    res, _ = go(made, rules=restore_rules(counts=[("tenants", "t1", 1), ("runs", "t1", 3)], rls=["audit_events"]))
    assert res["count_mismatches"] == ["runs"]
    assert res["rls_gaps"] == ["audit_events"]
    text = "\n".join(restore.instructions(res))
    assert "STOP" in text and "audit_events" in text


def test_pg_restore_failure_is_redacted_and_database_flagged(made):
    class Fail(FakeRunner):
        def run(self, argv, env=None):
            if argv[0] == "pg_restore":
                self.calls.append((list(argv), {}))
                return ops_common.Result(1, "", "FATAL: password=hunter2-secret-pw")
            return super().run(argv, env)
    with pytest.raises(OpsError) as e:
        go(made, runner=Fail(restore_rules()))
    assert "hunter2" not in str(e.value) and "partially" in str(e.value)


def test_instructions_state_reconcile_only_mode(made):
    res, _ = go(made)
    text = "\n".join(restore.instructions(res))
    for needle in ("ADMISSION STAYS CLOSED", "rf-workflow", "rf-read", "rf-write", "rf-model", "reopen_gate.py",
                   "RET-10"):
        assert needle in text


def _temporal_backup(allow_tmp, backup_kwargs, mig):
    r = FakeRunner(backup_rules(alembic="r2"))
    kw = {**backup_kwargs, "databases": ["app=relayforge", "temporal=temporal"], "temporal_user": "rf_temporal_backup"}
    return backup.run_backup(runner=r, now=lambda: T0, **kw), mig, r


def test_temporal_restore_is_separate_and_needs_version(allow_tmp, backup_kwargs, mig):
    made = _temporal_backup(allow_tmp, backup_kwargs, mig)
    with pytest.raises(OpsError, match="expected-temporal-version"):
        go(made, kind="temporal", target_db="temporal_restore")
    with pytest.raises(OpsError, match="version mismatch"):
        go(made, kind="temporal", target_db="temporal_restore", expected_temporal_version="1.25.0")
    res, runner = go(made, kind="temporal", target_db="temporal_restore", expected_temporal_version="1.26.2")
    assert res["kind"] == "temporal"
    assert not any("alembic_version" in s for s in runner.sql_calls())


def test_kind_missing_from_manifest(made):
    with pytest.raises(OpsError, match="no temporal database"):
        go(made, kind="temporal", target_db="t_restore", expected_temporal_version="1.26.2")


def test_cli_requires_flag_and_prints_refusal(made, capsys):
    d, _, _ = made
    rc = restore.main(["--backup-dir", str(d), "--kind", "app", "--target-db", "x1", "--host", "h", "--user", "rf_restore"])
    assert rc == 2 and "i-understand-destructive" in capsys.readouterr().out


def test_cli_print_checks(capsys):
    assert restore.main(["--print-checks"]) == 0
    assert "outbox_would_redeliver_command" in capsys.readouterr().out


# ---- review round A: C-06 non-empty guard, C-09 manifest integrity, C-12 role preflight, C-10/C-13 notes
@pytest.mark.parametrize("extra,what", [
    (("1", "0", "0", "0"), "1 functions"), (("0", "2", "0", "0"), "2 types"),
    (("0", "0", "3", "0"), "3 large objects"), (("0", "0", "0", "1"), "1 extensions"),
])
def test_refuses_database_with_only_non_relation_objects(made, extra, what):
    runner = FakeRunner(restore_rules(exists=True, extra=extra))
    with pytest.raises(OpsError, match="not empty") as e:
        go(made, runner=runner)
    assert what in str(e.value)
    assert no_db_changes(runner)


def test_unknown_emptiness_fails_closed(made):
    rules = [r for r in restore_rules(exists=True) if "pg_proc" not in r[0]]
    runner = FakeRunner(rules)
    with pytest.raises(OpsError, match="cannot determine"):
        go(made, runner=runner)
    assert no_db_changes(runner)


def test_manifest_pin_is_required_unless_drill(made):
    d, mig, _ = made
    with pytest.raises(OpsError, match="expected-manifest-sha256"):
        go(made, allow_unpinned_manifest=False)


def test_missing_digest_sidecar_is_refused(made):
    d, _, _ = made
    (d / "manifest.json.sha256").unlink()
    with pytest.raises(OpsError, match="sidecar"):
        go(made)


def test_extended_expiry_with_sidecar_recomputed_fails_authentication(made):
    d, _, _ = made
    mp = d / "manifest.json"
    mp.write_text(mp.read_text().replace('"retention_days": 30', '"retention_days": 9999'))
    (d / "manifest.json.sha256").write_text(f"{ops_common.sha256_file(mp)}  manifest.json\n")
    with pytest.raises(OpsError, match="authentication failed"):
        go(made)


def test_missing_mac_is_refused_for_real_cipher(made):
    d, _, _ = made
    (d / "manifest.json.hmac").unlink()
    with pytest.raises(OpsError, match="not authenticated"):
        go(made)


def test_role_missing_or_not_member_is_refused_before_create_database(made):
    for owner_role, msg in ((("0", "f", "t"), "does not exist"), (("1", "f", "t"), "cannot SET ROLE"),
                            (("1", "t", "f"), "cannot create databases")):
        runner = FakeRunner(restore_rules(owner_role=owner_role))
        with pytest.raises(OpsError, match=msg):
            go(made, runner=runner)
        assert no_db_changes(runner)


def test_staging_is_outside_backup_dir_and_removed(made):
    d, _, _ = made
    res, runner = go(made)
    pr = next(c[0] for c in runner.calls if c[0][0] == "pg_restore")
    dump = pathlib.Path(pr[-1])
    assert d.resolve() not in dump.parents and not dump.exists() and not dump.parent.exists()
    assert not any(p.name.startswith(".restore_staging") for p in d.iterdir())


def test_notes_flag_partial_and_unquiesced(allow_tmp, backup_kwargs, mig):
    r = FakeRunner(backup_rules(alembic="r2"))
    d = backup.run_backup(runner=r, now=lambda: T0, **{**backup_kwargs, "quiesce_attested": False})
    res, _ = go((d, mig, r))
    notes = " ".join(res["notes"])
    assert "partial backup set" in notes and "quiesce was not attested" in notes


def test_pg_restore_error_context_lines_are_dropped(made):
    class R(FakeRunner):
        def run(self, argv, env=None):
            if argv[0] == "pg_restore":
                from ops_common import Result
                return Result(1, "", "pg_restore: error: boom\nCONTEXT: COPY runs, line 3: \"secret goal text\"\nDETAIL: Key (id)=(1)")
            return super().run(argv, env)
    with pytest.raises(OpsError) as e:
        go(made, runner=R(restore_rules()))
    assert "secret goal text" not in str(e.value) and "boom" in str(e.value)


def test_network_host_defaults_to_verify_full_and_socket_to_none(made):
    res, runner = go(made)
    assert all(c[1].get("PGSSLMODE") == "verify-full" for c in runner.calls if c[0][0] in ("psql", "pg_restore"))
    assert ops_common.Conn("/var/run/pg", "5432", "u").env().get("PGSSLMODE") is None
    assert ops_common.Conn("db", "5432", "u", None, "require").env()["PGSSLMODE"] == "require"
    with pytest.raises(OpsError, match="sslmode"):
        go(made, sslmode="bogus")


def test_pgpassfile_must_be_private(made, tmp_path):
    p = tmp_path / "pw"
    p.write_text("x")
    p.chmod(0o644)
    with pytest.raises(OpsError, match="mode"):
        go(made, pgpassfile=str(p))
    with pytest.raises(OpsError, match="does not exist"):
        go(made, pgpassfile=str(tmp_path / "none"))


@pytest.mark.parametrize("role", ["temporal"])
def test_live_temporal_role_is_refused_for_restore(made, role):
    with pytest.raises(OpsError, match="must not be used"):
        go(made, user=role)
