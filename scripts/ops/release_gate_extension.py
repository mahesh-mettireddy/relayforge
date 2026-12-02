"""Release gate extension (TASK-49): mandatory test suites must be proven by JUnit evidence for the exact commit.

The existing gate (scripts/ci/release_gate.py) trusts job conclusions. A job can succeed without running a suite
(deselected, path filter, renamed directory). This checker is additive: it reads a manifest of mandatory suites and
the JUnit evidence and fails when a suite is missing, skipped, failing, empty, internally inconsistent (hash mismatch), or from another commit.
The sha256 index is written by the same job into the same artifact, so it catches accidents, not a producer that rewrites
both files. Run identity and trust come from verify_release_gate.py, which hands this step its run id.

Manifest (JSON):  {"suites": [{"name": "operations", "junit": "operations-junit.xml",
                               "classname_prefix": "tests.operations", "min_tests": 1}]}
Evidence index (JSON, written by the producing job): {"commit": "<40 hex>", "artifacts": {"<file>": "<sha256>"}}

Usage: python scripts/ops/release_gate_extension.py --manifest M --evidence-dir D --commit SHA [--require operations]
"""
from __future__ import annotations

import argparse
import hashlib
import json
import pathlib
import re
import sys
import xml.etree.ElementTree as ET  # noqa: S405  (DOCTYPE and ENTITY are rejected before parsing)

SHA_RE = re.compile(r"[0-9a-f]{40}")
DEFAULT_REQUIRED = ("operations",)


def _suite_findings(suite: dict, xml_bytes: bytes) -> list[str]:
    name = suite["name"]
    if b"\x00" in xml_bytes or xml_bytes[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return [f"{name}: JUnit file is not 8 bit encoded (NUL byte or UTF-16 BOM), refusing to parse"]
    head = xml_bytes[:4096].lower()
    if b"<!doctype" in head or b"<!entity" in xml_bytes.lower():
        return [f"{name}: JUnit file contains DOCTYPE or ENTITY, refusing to parse"]
    try:
        root = ET.fromstring(xml_bytes)  # noqa: S314
    except ET.ParseError as exc:
        return [f"{name}: JUnit file is not valid XML ({exc})"]
    prefix = suite["classname_prefix"]
    matched = skipped = bad = 0
    for tc in root.iter("testcase"):
        cls = tc.get("classname", "")
        if cls != prefix and not cls.startswith(prefix + "."):
            continue
        matched += 1
        if tc.find("skipped") is not None:
            skipped += 1
        if tc.find("failure") is not None or tc.find("error") is not None:
            bad += 1
    out = []
    if matched < int(suite.get("min_tests", 1)):
        out.append(f"{name}: {matched} tests under {prefix}, need at least {suite.get('min_tests', 1)}")
    if skipped:
        out.append(f"{name}: {skipped} skipped tests (skipped is not passed)")
    if bad:
        out.append(f"{name}: {bad} failed or errored tests")
    return out


def check(manifest: dict, evidence: dict, files: dict[str, bytes], commit: str, required: tuple[str, ...] = DEFAULT_REQUIRED) -> list[str]:
    """Return findings; an empty list means every mandatory suite is proven for `commit`."""
    findings: list[str] = []
    if not SHA_RE.fullmatch(commit):
        return [f"expected commit {commit!r} is not a full 40 character SHA"]
    if evidence.get("commit") != commit:
        findings.append(f"evidence is for commit {evidence.get('commit')!r}, expected {commit}")
    suites = {s["name"]: s for s in manifest.get("suites", [])}
    for name in required:
        if name not in suites:
            findings.append(f"{name}: mandatory suite is not listed in the manifest")
    artifacts = evidence.get("artifacts", {})
    for name, suite in suites.items():
        fname = suite["junit"]
        data = files.get(fname)
        if data is None:
            findings.append(f"{name}: JUnit evidence {fname} is missing")
            continue
        digest = hashlib.sha256(data).hexdigest()
        if artifacts.get(fname) != digest:
            findings.append(f"{name}: JUnit evidence {fname} does not match the recorded sha256")
            continue
        findings += _suite_findings(suite, data)
    return findings


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--manifest", required=True)
    ap.add_argument("--evidence-dir", required=True)
    ap.add_argument("--commit", required=True)
    ap.add_argument("--require", action="append", default=None, help="mandatory suite name (default: operations)")
    a = ap.parse_args(argv)
    d = pathlib.Path(a.evidence_dir)
    manifest = json.loads(pathlib.Path(a.manifest).read_text(encoding="utf-8"))
    idx = d / "evidence.json"
    evidence = json.loads(idx.read_text(encoding="utf-8")) if idx.exists() else {}
    files = {p.name: p.read_bytes() for p in d.iterdir() if p.is_file()}
    findings = check(manifest, evidence, files, a.commit, tuple(a.require or DEFAULT_REQUIRED))
    for f in findings:
        print(f"FAIL {f}")
    print("mandatory suites:", "PROVEN" if not findings else "NOT PROVEN")
    return 1 if findings else 0


if __name__ == "__main__":
    sys.exit(main())
