"""Fail unless the collected ci-supply-chain artifacts hold every expected file, bound to the candidate commit.

Usage: verify_supply_chain_evidence.py <collected_dir> <commit_sha>
download-artifact places each artifact in <collected_dir>/<artifact name>/. Each image needs a digest record whose
commit equals the candidate SHA, a CycloneDX SBOM and a Trivy report. The dependency audits, gitleaks report and
licence files must exist and be non-empty.
"""
import json
import pathlib
import re
import sys

IMAGES = ("relayforge-api", "relayforge-worker", "relayforge-frontend", "relayforge-caddy", "relayforge-gateway")


def expected(image: str) -> list[str]:
    return [f"supply-{image}/{image}.{kind}" for kind in ("digest.json", "cdx.json", "trivy.json", "trivy-db.json")]


EXPECTED_SINGLE = [
    "supply-trivy-db/trivy-db-metadata.json",
    "supply-trivy-db/trivy-version.json",
    "supply-python-audit/pip-audit.json",
    "supply-npm-audit-frontend/npm-audit-frontend.json",
    "supply-npm-audit-reasoning-worker/npm-audit-reasoning-worker.json",
    "supply-gitleaks/gitleaks.json",
    "supply-licences/NOTICES.md",
    "supply-licences/lockfile-sbom/backend.cdx.json",
]


def verify(root: pathlib.Path, commit: str) -> list[str]:
    findings = []
    files = [f for img in IMAGES for f in expected(img)] + EXPECTED_SINGLE
    for rel in files:
        p = root / rel
        if not p.is_file() or p.stat().st_size == 0:
            findings.append(f"missing or empty: {rel}")
    for img in IMAGES:
        p = root / f"supply-{img}/{img}.digest.json"
        if not p.is_file():
            continue
        rec = json.loads(p.read_text(encoding="utf-8"))
        if rec.get("commit") != commit:
            findings.append(f"{img}: digest record is for commit {rec.get('commit')}, not {commit}")
        if not re.fullmatch(r"sha256:[0-9a-f]{64}", rec.get("image_id", "")):
            findings.append(f"{img}: bad image id")
    return findings


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print(__doc__)
        return 2
    findings = verify(pathlib.Path(argv[0]), argv[1])
    for f in findings:
        print("FAIL", f)
    print("supply-chain evidence:", "complete" if not findings else f"{len(findings)} findings")
    return 1 if findings else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
