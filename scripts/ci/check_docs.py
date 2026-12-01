"""Deterministic documentation checks. Exits non-zero on any finding."""
import pathlib
import re
import sys

DOCS = pathlib.Path("docs")
LINK = re.compile(r"\]\(([^)#\s]+)(#[^)]*)?\)")
findings: list[str] = []

for md in sorted(DOCS.rglob("*.md")):
    text = md.read_text(encoding="utf-8")
    if "\u00c2\u00a7" in text or "\u00e2\u20ac" in text:
        findings.append(f"{md}: mojibake (double-encoded UTF-8)")
    for m in LINK.finditer(text):
        target = m.group(1)
        if re.match(r"^[a-z]+:", target):
            continue
        if not (md.parent / target).resolve().exists():
            findings.append(f"{md}: broken link {target}")

# CA-1 renamed run_revision to control_revision (D-A20). The old name must not survive in contracts.
for name in ("LLD.md", "DATA_MODEL.md", "API_CONTRACTS.md"):
    p = DOCS / name
    if p.exists():
        for i, line in enumerate(p.read_text(encoding="utf-8").splitlines(), 1):
            if re.search(r"\b(expected_)?run_revision\b", line):
                findings.append(f"{p}:{i}: stale name run_revision (use control_revision, D-A20)")

for f in findings:
    print(f)
print(f"{len(findings)} finding(s)")
sys.exit(1 if findings else 0)
