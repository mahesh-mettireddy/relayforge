"""Verify that collected supply-chain artifacts belong to the candidate.

Usage: verify_supply_chain_evidence.py <collected_dir> <commit_sha>
Each image needs a digest record for the candidate SHA, a CycloneDX SBOM and a Trivy report for the
recorded image, and metadata matching the shared Trivy database. Dependency audits, the gitleaks
report and licence files must exist and be non-empty.
"""
import hashlib
import json
import pathlib
import re
import sys
from typing import Any

from verify_scan_report import trivy, trivy_db

IMAGES = (
    "relayforge-api", "relayforge-worker", "relayforge-frontend", "relayforge-caddy", "relayforge-gateway",
)


def expected(image: str) -> list[str]:
    kinds = ("digest.json", "cdx.json", "trivy.json", "trivy-db.json")
    return [f"supply-{image}/{image}.{kind}" for kind in kinds]


EXPECTED_SINGLE = [
    "supply-trivy-db/trivy-db-metadata.json",
    "supply-trivy-db/trivy-version.json",
    "supply-python-audit/pip-audit.json",
    "supply-npm-audit-frontend/npm-audit-frontend.json",
    "supply-npm-audit-reasoning-worker/npm-audit-reasoning-worker.json",
    "supply-gitleaks/gitleaks.json",
    "supply-licences/NOTICES.md",
    "supply-licences/lockfile-sbom/backend.cdx.json",
    "supply-licences/lockfile-sbom/frontend.cdx.json",
    "supply-licences/lockfile-sbom/reasoning-worker.cdx.json",
]


def _object(data: Any) -> dict[str, Any]:
    return data if isinstance(data, dict) else {}


def _read(root: pathlib.Path, rel: str, findings: list[str]) -> dict[str, Any] | None:
    p = root / rel
    if not p.is_file() or p.stat().st_size == 0:
        return None  # The completeness check reports this path.
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = None
    if not isinstance(data, dict):
        findings.append(f"not a JSON object: {rel}")
        return None
    return data


def verify(root: pathlib.Path, commit: str) -> list[str]:
    findings: list[str] = []
    files = [f for img in IMAGES for f in expected(img)] + EXPECTED_SINGLE
    for rel in files:
        p = root / rel
        if not p.is_file() or p.stat().st_size == 0:
            findings.append(f"missing or empty: {rel}")
    db = _read(root, "supply-trivy-db/trivy-db-metadata.json", findings)
    if db is not None:
        try:
            trivy_db(db, None, 1)
        except LookupError as exc:
            findings.append(f"shared Trivy database: {exc}")
    for img in IMAGES:
        prefix = f"supply-{img}/{img}"
        rec = _read(root, f"{prefix}.digest.json", findings)
        sbom = _read(root, f"{prefix}.cdx.json", findings)
        scan = _read(root, f"{prefix}.trivy.json", findings)
        image_db = _read(root, f"{prefix}.trivy-db.json", findings)
        if db is not None and image_db is not None and image_db != db:
            findings.append(f"{img}: Trivy database metadata differs from the shared database")
        if rec is None:
            continue
        if rec.get("commit") != commit:
            findings.append(f"{img}: digest record is not for candidate commit {commit}")
        image_id = rec.get("image_id")
        if not isinstance(image_id, str) or not re.fullmatch(r"sha256:[0-9a-f]{64}", image_id):
            findings.append(f"{img}: bad image id")
            continue
        if scan is not None and _object(scan.get("Metadata")).get("ImageID") != image_id:
            findings.append(f"{img}: Trivy report is for a different image")
        if sbom is not None:
            component = _object(_object(sbom.get("metadata")).get("component"))
            if component.get("name") != img or component.get("version") != image_id:
                findings.append(f"{img}: SBOM is for a different image")
    return findings


def candidate_evidence(root: pathlib.Path, commit: str) -> dict[str, Any]:
    images = {}
    hashes = {}
    counts = dict.fromkeys(("HIGH", "CRITICAL"), 0)
    for image in IMAGES:
        digest, sbom, scan, _ = (root / path for path in expected(image))
        image_id = json.loads(digest.read_text())["image_id"]
        images[image] = image_id
        hashes[image] = hashlib.sha256(sbom.read_bytes()).hexdigest()
        report = json.loads(scan.read_text())
        for severity in counts:
            n, _ = trivy(report, image_id, 1, frozenset({severity}))
            counts[severity] += n
    return {
        "build_sha": commit,
        "images": images,
        "sbom": {
            "sha256": hashlib.sha256(json.dumps(hashes, sort_keys=True).encode()).hexdigest(),
            "image_hashes": hashes,
        },
        "vulnerabilities": {"scanner": "trivy", "high": counts["HIGH"], "critical": counts["CRITICAL"]},
        "review": {"status": "pending"},
    }


def main(argv: list[str]) -> int:
    if len(argv) not in (2, 3):
        print(__doc__)
        return 2
    findings = verify(pathlib.Path(argv[0]), argv[1])
    for f in findings:
        print("FAIL", f)
    if not findings and len(argv) == 3:
        try:
            evidence = candidate_evidence(pathlib.Path(argv[0]), argv[1])
        except LookupError as exc:
            print("FAIL", exc)
            return 1
        pathlib.Path(argv[2]).write_text(json.dumps(evidence, indent=2) + "\n", encoding="utf-8")
    print("supply-chain evidence:", "complete" if not findings else f"{len(findings)} findings")
    return 1 if findings else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
