"""ADR-22 write-capability registration gate (TASK-41), CI check.

Fails when a deployment profile enables the write capability (RELAYFORGE_ENABLE_WRITE_CAPABILITY set to a truthy
value, or passed through from the host environment, in any file under deploy/, examples/, scripts/ or .demo/)
while any of T09, T12, T13, T14, T16, T17 or T22 is not VERIFIED in docs/evidence/status_overrides.csv with
run-url|commit-sha|job|tests evidence (B2-08). The check reads a committed file. It does not call GitHub, so it
cannot prove a run exists; an open gate is a claim to verify in CI, not a proof. The decision itself is `relayforge.forge.write_gate`, loaded from its file
so that this script needs no installed dependencies. Without a profile that enables writes it reports the gate
state and passes.

    python scripts/ci/check_write_gate.py [--root DIR]
"""
import argparse
import importlib.util
import pathlib
import re
import sys

NAME = "RELAYFORGE_ENABLE_WRITE_CAPABILITY"
ENABLE = re.compile(NAME + r"\s*[:=]\s*[\"']?(1|true|yes|on)\b", re.IGNORECASE)
# The value comes from the host or a variable at run time: `docker run -e NAME`, a bare list item `- NAME`, or
# `NAME: ${NAME...}`. The scan cannot know the value, so it counts as enabling.
INHERITED = re.compile(
    r"(?:-e\s+|--env\s+)[\"']?" + NAME + r"(?![=\w])|^\s*-\s+[\"']?" + NAME + r"[\"']?\s*$|"
    + NAME + r"\s*[:=]\s*[\"']?\$\{?",
    re.IGNORECASE | re.MULTILINE,
)
SCAN_DIRS = ("deploy", "examples", "scripts", ".demo")
SCANNED = (".yml", ".yaml", ".env", ".json", ".sh", ".tpl", ".tmpl", ".example")


def load_gate(root: pathlib.Path):
    path = root / "backend" / "src" / "relayforge" / "forge" / "write_gate.py"
    spec = importlib.util.spec_from_file_location("relayforge_write_gate", path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module  # dataclasses need the module registered
    spec.loader.exec_module(module)
    return module


def profiles_enabling_writes(root: pathlib.Path) -> list[str]:
    found = []
    this = pathlib.Path(__file__).resolve()
    for name in SCAN_DIRS:
        base = root / name
        for path in sorted(base.rglob("*")) if base.is_dir() else []:
            if path.resolve() == this or not path.is_file():
                continue
            if not (path.suffix in SCANNED or path.name.startswith(".env") or path.name == "runtime.env"):
                continue
            try:
                text = path.read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError):
                continue
            if ENABLE.search(text) or INHERITED.search(text):
                found.append(str(path.relative_to(root)))
    return found


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", default=str(pathlib.Path(__file__).resolve().parents[2]))
    root = pathlib.Path(parser.parse_args(argv).root)
    gate = load_gate(root)
    result = gate.check_write_gate(root / "docs" / "evidence" / "status_overrides.csv")
    enabling = profiles_enabling_writes(root)
    state = "OPEN" if result.is_open else "CLOSED"
    print(f"write capability gate: {state}; verified {list(result.verified)}")
    for reason in result.reasons:
        print(f"  {reason}")
    if enabling and not result.is_open:
        print("FAIL: a deployment profile enables the write capability while the gate is closed:")
        for name in enabling:
            print(f"  {name}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
