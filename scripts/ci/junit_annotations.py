"""Turn JUnit failures into GitHub error annotations and a step summary.

Annotations are readable through the public check-runs API without authentication, which is the
fallback for reading CI failures when the GitHub CLI is not available. Messages are truncated and
passed through the log redactor patterns first.
"""
import os
import pathlib
import sys
import xml.etree.ElementTree as ET

sys.path.insert(0, str(pathlib.Path(__file__).parent))
from redact_logs import redact  # noqa: E402


def main(*paths: str) -> int:
    roots = []
    for path in paths:
        p = pathlib.Path(path)
        if not p.exists():
            print(f"::error::no junit file produced (tests did not run): {path}")
            continue
        roots.append(ET.parse(p).getroot())
    if not roots:
        return 0
    total = fail = skip = 0
    lines = []
    for case in (c for root in roots for c in root.iter("testcase")):
        total += 1
        name = f"{case.get('classname', '')}.{case.get('name', '')}"
        bad = case.find("failure") if case.find("failure") is not None else case.find("error")
        if case.find("skipped") is not None:
            skip += 1
        if bad is not None:
            fail += 1
            msg = redact(" ".join((bad.get("message") or bad.text or "").split()))[:600]
            print(f"::error title=FAILED {name[:120]}::{msg}")
            lines.append(f"| FAILED | {name} |")
    summary = f"tests={total} failed={fail} skipped={skip} passed={total - fail - skip}"
    print(summary)
    print(f"::notice title=junit summary::{summary}")
    out = os.environ.get("GITHUB_STEP_SUMMARY")
    if out:
        with open(out, "a", encoding="utf-8") as f:
            f.write(f"### {summary}\n" + "\n".join(lines) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main(*sys.argv[1:]))
