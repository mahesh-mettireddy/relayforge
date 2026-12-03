"""Gate on a Playwright JUnit file, then write a sanitized copy.

Fails when zero tests ran, when any test was skipped, when a required project has no executed test, or
when a test failed. Secret values named by --scrub-env are removed from the sanitized copy, which is the
only JUnit file that may be uploaded.
"""
import argparse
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


def evaluate(root: ET.Element, required: list[str]) -> list[str]:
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
    args = ap.parse_args()
    with open(args.junit, encoding="utf-8") as fh:
        sanitized = redact_xml(fh.read(), tuple(os.environ.get(var, "") for var in args.scrub_env))
    os.makedirs(os.path.dirname(args.out) or ".", exist_ok=True)
    with open(args.out, "w", encoding="utf-8") as fh:
        fh.write(sanitized)
    findings = evaluate(ET.fromstring(sanitized), args.require_project)  # noqa: S314 (sanitized CI XML)
    for f in findings:
        print(f"::error::{f}")
    if findings:
        return 1
    print("playwright junit ok")
    return 0


if __name__ == "__main__":
    sys.exit(main())
