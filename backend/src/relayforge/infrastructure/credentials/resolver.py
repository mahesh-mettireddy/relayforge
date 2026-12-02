"""SecretResolver: credentials come from secret files, are held in a `Secret` wrapper and never printed.

Connector configuration stores a secret *reference* (a file name), never a value. The worker resolves the
reference at call time. The API process holds no resolver and no credential (INV-14, SEC-83).
"""

from __future__ import annotations

import os
import re
import stat
from pathlib import Path

from relayforge.application.ports.secrets import Secret, SecretError, SecretResolver

MAX_SECRET_BYTES = 8 * 1024
_REF = re.compile(r"[a-z0-9][a-z0-9_.-]{0,63}")


class FileSecretResolver:
    """Resolves `ref` to the content of `<root>/<ref>`. Fails explicitly on a missing or unsafe secret."""

    def __init__(self, root: Path) -> None:
        self._root = root.resolve()
        if not self._root.is_dir():
            raise SecretError("secret directory is missing")

    def resolve(self, ref: str) -> Secret:
        if not _REF.fullmatch(ref):
            raise SecretError("invalid secret reference")
        path = self._root / ref
        try:
            fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC)
        except OSError as exc:
            raise SecretError(f"secret {ref!r} is not readable") from exc
        try:
            st = os.fstat(fd)
            if not stat.S_ISREG(st.st_mode):
                raise SecretError(f"secret {ref!r} is not a regular file")
            if st.st_mode & stat.S_IWOTH:
                raise SecretError(f"secret {ref!r} is world-writable")
            if st.st_size > MAX_SECRET_BYTES:
                raise SecretError(f"secret {ref!r} is too large")
            raw = os.read(fd, MAX_SECRET_BYTES + 1)
        finally:
            os.close(fd)
        try:
            value = raw.decode("utf-8").strip()
        except UnicodeDecodeError as exc:
            raise SecretError(f"secret {ref!r} is not UTF-8") from exc
        if not value:
            raise SecretError(f"secret {ref!r} is empty")
        return Secret(value)


__all__ = ["FileSecretResolver", "Secret", "SecretError", "SecretResolver"]
