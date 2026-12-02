"""SEC-80: file read adapter, fixed root, traversal and symlink escapes, bounds."""

from __future__ import annotations

import os
import uuid
from pathlib import Path

import pytest
from forgeutil import TENANT_A, ctx_for

from relayforge.application.ports.types import ReadCall
from relayforge.forge.errors import Rejected
from relayforge.forge.files import FileReadAdapter


def call(path: object) -> ReadCall:
    return ReadCall(uuid.uuid4(), 1, {"path": path}, 1)  # type: ignore[arg-type]


@pytest.fixture()
def root(tmp_path: Path) -> Path:
    r = tmp_path / "root"
    (r / "sub").mkdir(parents=True)
    (r / "ok.csv").write_text("a,b\n1,2\n")
    (r / "sub" / "deep.txt").write_text("deep")
    (r / "big.txt").write_bytes(b"x" * 5000)
    (r / "bad.txt").write_bytes(b"\xff\xfe\xfa")
    (r / "secret.pem").write_text("not served")
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "leak.txt").write_text("outside the root")
    (r / "link.txt").symlink_to(outside / "leak.txt")
    (r / "linkdir").symlink_to(outside, target_is_directory=True)
    (r / "inner-link.txt").symlink_to(r / "ok.csv")
    os.mkfifo(r / "pipe.txt")
    return r


async def test_reads_a_file_with_checksum(root: Path) -> None:
    res = await FileReadAdapter(root).read(ctx_for(TENANT_A), call("sub/deep.txt"))
    assert res.data["text"] == "deep" and res.data["source"] == "sub/deep.txt"
    assert len(res.data["sha256"]) == 64 and res.resource_version == res.data["sha256"]


SYNTAX = ["../outside/leak.txt", "sub/../../outside/leak.txt", "/etc/passwd", "ok.csv\x00.txt", "sub\\deep.txt",
          "", ".", "./ok.csv", "sub//deep.txt", "a" * 300, "secret.pem", 5, None]
FILESYSTEM = ["missing.txt", "sub", "link.txt", "linkdir/leak.txt", "inner-link.txt", "pipe.txt"]


@pytest.mark.parametrize("path", SYNTAX)
async def test_malformed_paths_are_rejected_before_any_io(root: Path, path: object) -> None:
    a = FileReadAdapter(root)
    assert not (await a.validate_input(call(path))).ok
    with pytest.raises(Rejected):
        await a.read(ctx_for(TENANT_A), call(path))


@pytest.mark.parametrize("path", FILESYSTEM)
async def test_symlinks_fifos_directories_and_missing_files_are_rejected(root: Path, path: str) -> None:
    with pytest.raises(Rejected):
        await FileReadAdapter(root).read(ctx_for(TENANT_A), call(path))


async def test_size_and_encoding_limits(root: Path) -> None:
    a = FileReadAdapter(root, max_bytes=4096)
    with pytest.raises(Rejected, match="large"):
        await a.read(ctx_for(TENANT_A), call("big.txt"))
    with pytest.raises(Rejected, match="encoding"):
        await a.read(ctx_for(TENANT_A), call("bad.txt"))


async def test_extra_arguments_are_rejected(root: Path) -> None:
    out = await FileReadAdapter(root).validate_input(ReadCall(uuid.uuid4(), 1, {"path": "ok.csv", "root": "/"}, 1))  # type: ignore[arg-type]
    assert not out.ok
