"""Paths and child-process helpers shared by the chaos tests. Test code only."""
import os
import signal
import subprocess
from pathlib import Path

HERE = Path(__file__).resolve().parent
TESTS = HERE.parent
REPO = TESTS.parent
HELPER_DIRS = [HERE, TESTS / "reliability" / "dispatch", TESTS / "reliability" / "run", TESTS / "security",
               TESTS / "fixtures"]


def helper_pythonpath() -> str:
    """PYTHONPATH for a child process (a killed worker or relay) that imports the same helpers."""
    return os.pathsep.join([*(str(d) for d in HELPER_DIRS), os.environ.get("PYTHONPATH", "")])


def sigkill(proc: "subprocess.Popen[bytes]") -> None:
    """Kill without any cleanup and confirm the process died of the signal."""
    os.kill(proc.pid, signal.SIGKILL)
    assert proc.wait(timeout=10) == -signal.SIGKILL
