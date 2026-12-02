"""File read adapter: one fixed root, no traversal, no symlinks, bounded, typed (SEC-80)."""

from __future__ import annotations

import asyncio
import hashlib
import os
import stat
from collections.abc import Collection
from pathlib import Path, PurePosixPath

from relayforge.application.ports.types import ReadCall, ReadResult, ValidationOutcome
from relayforge.domain.ids import TenantContext
from relayforge.forge.errors import Rejected


class FileReadAdapter:
    def __init__(
        self,
        root: Path,
        *,
        allowed_suffixes: Collection[str] = (".txt", ".csv"),
        max_bytes: int = 1024 * 1024,
    ) -> None:
        self._root = root.resolve()
        if not self._root.is_dir():
            raise ValueError("file root is missing")
        self._suffixes = frozenset(allowed_suffixes)
        self._max_bytes = max_bytes

    def _relative(self, call: ReadCall) -> PurePosixPath:
        rel = call.arguments.get("path")
        if set(call.arguments) != {"path"} or not isinstance(rel, str) or not rel or len(rel) > 255:
            raise Rejected("arguments are {path}")
        if "\x00" in rel or "\\" in rel:
            raise Rejected("bad path")
        p = PurePosixPath(rel)
        if str(p) != rel or p.is_absolute() or any(part in (".", "..") for part in p.parts):
            raise Rejected("bad path")
        if p.suffix not in self._suffixes:
            raise Rejected("type not allowed")
        return p

    async def validate_input(self, call: ReadCall) -> ValidationOutcome:
        try:
            self._relative(call)
        except Rejected as exc:
            return ValidationOutcome(ok=False, errors=(str(exc),))
        return ValidationOutcome(ok=True)

    def _read_sync(self, rel: PurePosixPath) -> tuple[bytes, str]:
        # Walk component by component with O_NOFOLLOW so no part of the path can be a symlink,
        # and open relative to the parent descriptor so the path cannot change underneath us.
        flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC
        dir_fd = os.open(self._root, flags | os.O_DIRECTORY)
        try:
            for part in rel.parts[:-1]:
                try:
                    nxt = os.open(part, flags | os.O_DIRECTORY, dir_fd=dir_fd)
                except OSError as exc:
                    raise Rejected("not found or not a regular path") from exc
                os.close(dir_fd)
                dir_fd = nxt
            try:
                fd = os.open(rel.parts[-1], flags | os.O_NONBLOCK, dir_fd=dir_fd)
            except OSError as exc:
                raise Rejected("not found or not a regular path") from exc
        finally:
            os.close(dir_fd)
        try:
            st = os.fstat(fd)
            if not stat.S_ISREG(st.st_mode):
                raise Rejected("not a regular file")
            if st.st_size > self._max_bytes:
                raise Rejected("too large")
            data = os.read(fd, self._max_bytes + 1)
        finally:
            os.close(fd)
        if len(data) > self._max_bytes:
            raise Rejected("too large")
        return data, hashlib.sha256(data).hexdigest()

    async def read(self, ctx: TenantContext, call: ReadCall) -> ReadResult:
        rel = self._relative(call)
        data, digest = await asyncio.to_thread(self._read_sync, rel)
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise Rejected("invalid encoding") from exc
        return ReadResult(
            data={"text": text, "sha256": digest, "source": str(rel)},
            resource_version=digest,
            truncated=False,
            provenance=(f"file:{rel}",),
        )
