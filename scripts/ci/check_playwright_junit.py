"""Gate on a Playwright JUnit file, then write a sanitized copy.

Fails when zero tests ran, when any test was skipped, when a required project has no executed test, or
when a test failed. The only skips it accepts come from --guard-manifest, the file written by the browser live
guard (frontend/e2e/support/liveGuard.ts): L2 specs marked GATED, and only while this script's own read of the
write gate (scripts/ci/check_write_gate.py, from docs/evidence/status_overrides.csv) is CLOSED, and the named L1 gaps.
With an open gate every skip fails, whatever the manifest says. Secret values named by --scrub-env are removed from the sanitized copy, which is the
only JUnit file that may be uploaded.
"""
import argparse
import importlib.util
import json
import os
import re
import sys
import xml.etree.ElementTree as ET

from redact_logs import redact_xml


def project_of(classname: str, name: str) -> str | None:
    """Read the project prefix used by reporters configured to include it in a title."""
    for text in (classname, name):
        m = re.match(r"\s*\[([^\]]+)\]", text or "")
        if m:
            return m.group(1)
    return None


ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TIERS = os.path.join(ROOT, "frontend", "e2e", "support", "tiers.json")


def gated_registry(path: str = TIERS) -> set[str]:
    """`file::title` of the only specs that may be GATED L2 (frontend/e2e/support/tiers.json)."""
    with open(path, encoding="utf-8") as fh:
        return {f"{g['file']}::{g['title']}" for g in json.load(fh)["gated"]}


def spec_key(classname: str, name: str) -> str:
    """`file::title` of a JUnit testcase: the file is the last path segment of the classname."""
    file = (classname or "").split(" › ")[-1].strip().split("/")[-1]
    return f"{file}::{(name or '').split(' › ')[-1].strip()}"


def write_gate_closed(root: str = ROOT) -> bool:
    """True only when the committed evidence shows the write gate closed. Any doubt reads as not closed."""
    try:
        spec = importlib.util.spec_from_file_location("check_write_gate", os.path.join(root, "scripts/ci/check_write_gate.py"))
        module = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = module
        spec.loader.exec_module(module)
        gate = module.load_gate(__import__("pathlib").Path(root))
        return not gate.check_write_gate(os.path.join(root, "docs/evidence/status_overrides.csv")).is_open
    except Exception:  # noqa: BLE001 (an unreadable gate must not excuse a skip)
        return False


def _key(entry: object) -> str | None:
    if isinstance(entry, dict) and entry.get("title") and entry.get("file"):
        return f"{entry['file']}::{entry['title']}"
    return None


def manifest_findings(manifest: dict | None, registry: set[str] | None = None) -> list[str]:
    """A GATED entry outside the registry, or any flaky test, is a finding whatever the gate says."""
    if not manifest:
        return []
    registry = gated_registry() if registry is None else registry
    out = [f"gated but not registered in tiers.json: {_key(g) or g}" for g in manifest.get("gated", []) if _key(g) not in registry]
    out += [f"flaky (failed then passed on retry): {_key(f) or f}" for f in manifest.get("flaky", [])]
    return out


def accepted_skips(manifest: dict | None, gate_closed: bool, registry: set[str] | None = None) -> list[str]:
    """`file::title` of skipped tests that the live guard explained. GATED entries count only while the gate is
    closed and only when the spec is in the tiers.json registry, matched on file and title."""
    if not manifest:
        return []
    registry = gated_registry() if registry is None else registry
    keys = [k for g in manifest.get("gaps", []) if (k := _key(g))]
    if gate_closed and manifest.get("gate") == "CLOSED":
        keys += [k for g in manifest.get("gated", []) if (k := _key(g)) and k in registry]
    return keys


def evaluate(root: ET.Element, required: list[str], allowed_skips: list[str] | None = None) -> list[str]:
    cases = list(root.iter("testcase"))
    findings: list[str] = []
    if not cases:
        return ["zero tests ran"]
    # Playwright writes one suite per project and test file. The suite's hostname
    # is the project name even when the same file runs under multiple projects.
    projects = {
        case: project
        for suite in root.iter("testsuite")
        if (project := suite.get("hostname"))
        for case in suite.findall("testcase")
    }
    executed: dict[str, int] = {}
    for tc in cases:
        project = projects.get(tc) or project_of(tc.get("classname", ""), tc.get("name", "")) or ""
        label = f"{tc.get('classname', '')}::{tc.get('name', '')}"
        if tc.find("skipped") is not None:
            if spec_key(tc.get("classname", ""), tc.get("name", "")) in (allowed_skips or []):
                print(f"explained skip (GATED or named L1 gap, not a pass): {label}")
            else:
                findings.append(f"skipped: {label}")
            continue
        if tc.find("failure") is not None or tc.find("error") is not None:
            findings.append(f"failed: {label}")
        executed[project] = executed.get(project, 0) + 1
    for project in required:
        if executed.get(project, 0) == 0:
            findings.append(f"required Playwright project '{project}' executed no tests")
    return findings


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("junit")
    ap.add_argument("--require-project", action="append", default=[])
    ap.add_argument("--scrub-env", action="append", default=[])
    ap.add_argument("--out", required=True)
    ap.add_argument("--guard-manifest", help="live-guard.json written by the browser live guard")
    args = ap.parse_args()
    manifest = None
    if args.guard_manifest and os.path.exists(args.guard_manifest):
        with open(args.guard_manifest, encoding="utf-8") as fh:
            manifest = json.load(fh)
    with open(args.junit, encoding="utf-8") as fh:
        sanitized = redact_xml(fh.read(), tuple(os.environ.get(var, "") for var in args.scrub_env))
    os.makedirs(os.path.dirname(args.out) or ".", exist_ok=True)
    with open(args.out, "w", encoding="utf-8") as fh:
        fh.write(sanitized)
    if manifest is not None:  # titles and reasons only, uploaded beside the sanitized JUnit
        with open(os.path.join(os.path.dirname(args.out) or ".", "live-guard.json"), "w", encoding="utf-8") as fh:
            json.dump(manifest, fh, indent=2)
    findings = evaluate(ET.fromstring(sanitized), args.require_project, accepted_skips(manifest, write_gate_closed()))  # noqa: S314 (sanitized CI XML)
    findings += manifest_findings(manifest)
    for f in findings:
        print(f"::error::{f}")
    if findings:
        return 1
    print("playwright junit ok")
    return 0


if __name__ == "__main__":
    sys.exit(main())
