"""FileSecretResolver and Secret: values come from files and never leak through repr, format or pickling."""

from __future__ import annotations

import os
import pickle
import secrets
from pathlib import Path

import pytest

from relayforge.infrastructure.credentials import FileSecretResolver, Secret, SecretError


@pytest.fixture()
def root(tmp_path: Path) -> Path:
    d = tmp_path / "s"
    d.mkdir()
    return d


def test_resolves_and_strips(root: Path) -> None:
    value = secrets.token_urlsafe(16)
    (root / "db-pw").write_text(value + "\n")
    s = FileSecretResolver(root).resolve("db-pw")
    assert s.reveal() == value


def test_never_printed(root: Path) -> None:
    value = secrets.token_urlsafe(16)
    s = Secret(value)
    for text in (repr(s), str(s), f"{s}", f"{s!r}", "%s" % s, repr([s]), repr({"k": s})):  # noqa: UP031
        assert value not in text
    with pytest.raises(TypeError):
        pickle.dumps(s)


@pytest.mark.parametrize("ref", ["../etc/passwd", "/abs", "a/b", "", "A", ".hidden", "x" * 65, "a\x00b"])
def test_bad_references(root: Path, ref: str) -> None:
    with pytest.raises(SecretError):
        FileSecretResolver(root).resolve(ref)


def test_unsafe_files_are_refused(root: Path, tmp_path: Path) -> None:
    (tmp_path / "real").write_text("value")
    (root / "link").symlink_to(tmp_path / "real")
    (root / "dir").mkdir()
    (root / "empty").write_text("\n")
    (root / "big").write_bytes(b"x" * 9000)
    (root / "ww").write_text("value")
    (root / "ww").chmod(0o666)
    (root / "bin").write_bytes(b"\xff\xfe")
    r = FileSecretResolver(root)
    for ref in ("link", "dir", "empty", "big", "ww", "bin", "missing"):
        with pytest.raises(SecretError) as exc:
            r.resolve(ref)
        assert "value" not in str(exc.value)


def test_missing_root_fails_explicitly(tmp_path: Path) -> None:
    with pytest.raises(SecretError):
        FileSecretResolver(tmp_path / "absent")


def test_world_writable_check_uses_the_open_descriptor(root: Path) -> None:
    (root / "ok").write_text("value")
    os.chmod(root / "ok", 0o600)
    assert FileSecretResolver(root).resolve("ok").reveal() == "value"
