"""Fails if a traceability row is VERIFIED without an evidence link, or if the file is missing."""
import pathlib
import re
import sys

p = pathlib.Path("docs/REQUIREMENTS_TRACEABILITY.md")
if not p.exists():
    print("docs/REQUIREMENTS_TRACEABILITY.md is missing")
    sys.exit(1)
bad = []
for i, line in enumerate(p.read_text(encoding="utf-8").splitlines(), 1):
    if line.startswith("|") and "VERIFIED" in line and not re.search(r"https?://|evidence/", line):
        bad.append(f"line {i}: VERIFIED without evidence link")
print("\n".join(bad) or "ok")
sys.exit(1 if bad else 0)
