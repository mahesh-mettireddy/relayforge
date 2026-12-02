"""Fail unless every JUnit file exists, executed at least N tests, skipped none and has no failure or error.

Usage: check_junit_executed.py <file>:<min_tests> [...]. A missing file, an unparsable file or a count below the
minimum is a failure, so a suite that never ran can not read as a pass.
"""
import sys
import xml.etree.ElementTree as ET


def check(spec: str) -> list[str]:
    path, _, minimum = spec.rpartition(":")
    if not path or not minimum.isdigit():
        return [f"bad spec {spec!r}, expected <file>:<min_tests>"]
    try:
        root = ET.parse(path).getroot()
    except (OSError, ET.ParseError) as exc:
        return [f"{path}: cannot read ({exc.__class__.__name__})"]
    suites = [root] if root.tag == "testsuite" else list(root)
    tests = sum(int(s.get("tests", 0)) for s in suites)
    skipped = sum(int(s.get("skipped", 0)) for s in suites)
    bad = sum(int(s.get("failures", 0)) + int(s.get("errors", 0)) for s in suites)
    print(f"{path}: tests={tests} skipped={skipped} failed_or_error={bad} min={minimum}")
    out = []
    if tests < int(minimum):
        out.append(f"{path}: {tests} tests executed, at least {minimum} required")
    if skipped:
        out.append(f"{path}: {skipped} skipped tests")
    if bad:
        out.append(f"{path}: {bad} failures or errors")
    return out


def main(argv: list[str]) -> int:
    if not argv:
        print(__doc__)
        return 2
    findings = [f for spec in argv for f in check(spec)]
    for f in findings:
        print("FAIL", f)
    return 1 if findings else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
