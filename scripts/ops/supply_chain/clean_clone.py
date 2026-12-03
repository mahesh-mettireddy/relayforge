"""Clean-clone build verifier: clone a commit into a temporary directory and prove the build inputs are tracked."""
from __future__ import annotations

import pathlib
import subprocess
import tempfile
from collections.abc import Callable, Sequence

Runner = Callable[[Sequence[str], str], subprocess.CompletedProcess]


def _run(cmd: Sequence[str], cwd: str) -> subprocess.CompletedProcess:
    return subprocess.run(list(cmd), cwd=cwd, capture_output=True, text=True, check=False)  # noqa: S603


def verify(repo: str, commit: str, commands: list[list[str]], runner: Runner = _run) -> list[str]:
    """Return failures. The clone is checked out at exactly `commit`; each command runs in the clone."""
    failures: list[str] = []
    if "://" not in repo:
        repo = str(pathlib.Path(repo).resolve())
    with tempfile.TemporaryDirectory() as tmp:
        for cmd in (["git", "clone", "--no-checkout", repo, "clone"], ["git", "checkout", "--detach", commit]):
            cwd = tmp if cmd[1] == "clone" else f"{tmp}/clone"
            r = runner(cmd, cwd)
            if r.returncode != 0:
                return [f"{' '.join(cmd)} failed: {r.stderr.strip()[:200]}"]
        head = runner(["git", "rev-parse", "HEAD"], f"{tmp}/clone")
        if head.stdout.strip() != commit and not head.stdout.strip().startswith(commit):
            return [f"clone HEAD {head.stdout.strip()} is not the requested commit {commit}"]
        status = runner(["git", "status", "--porcelain"], f"{tmp}/clone")
        if status.stdout.strip():
            failures.append("clone is dirty after checkout")
        for cmd in commands:
            r = runner(cmd, f"{tmp}/clone")
            if r.returncode != 0:
                failures.append(f"{' '.join(cmd)} exited {r.returncode}: {(r.stderr or r.stdout).strip()[-200:]}")
    return failures
