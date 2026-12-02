"""ADR-22 write-capability registration gate (TASK-41), CI check.

Fails when a deployment profile enables the write capability (RELAYFORGE_ENABLE_WRITE_CAPABILITY set to a truthy
value under deploy/) while any of T09, T12, T13, T14, T16, T17 or T22 is not VERIFIED with a GitHub Actions run URL
in docs/evidence/status_overrides.csv. The decision itself is `relayforge.forge.write_gate`, loaded from its file
so that this script needs no installed dependencies. Without a profile that enables writes it reports the gate
state and passes.

    python scripts/ci/check_write_gate.py [--root DIR]
"""
import argparse
import importlib.util
import pathlib
import re
import sys

ENABLE = re.compile(r"RELAYFORGE_ENABLE_WRITE_CAPABILITY\s*[:=]\s*[\"']?(1|true|yes|on)\b", re.IGNORECASE)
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
    for path in sorted((root / "deploy").rglob("*")) if (root / "deploy").is_dir() else []:
        if path.is_file() and (path.suffix in SCANNED or path.name.startswith(".env")):
            try:
                text = path.read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError):
                continue
            if ENABLE.search(text):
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
