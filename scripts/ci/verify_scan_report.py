"""Prove that a scanner executed, and read its verdict, from the report file it wrote.

Usage: verify_scan_report.py <kind> <report> [--subject NAME] [--min N]
kinds: trivy (JSON image report), trivy-db (metadata.json of the vulnerability DB), cyclonedx (SBOM), pip-audit (JSON), npm-audit (JSON), gitleaks (JSON array).
Exit 0: the tool ran and found nothing. 1: it ran and reported findings. 2: no usable report, so the tool did not
run (missing file, empty file, wrong shape, too few packages). Exit 2 fails the job like exit 1 and says why.
No ignore list. Every vulnerability or leak counts, except that trivy accepts --fail-on SEV[,SEV] to set the failing
severities (the report itself always keeps every severity). Fixed and unfixed findings both count.
"""
from __future__ import annotations

import argparse
import json
import sys


def _load(path: str):
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError) as exc:
        raise LookupError(f"{path}: no usable report ({exc.__class__.__name__})") from exc


def trivy(data, subject: str | None, minimum: int, fail_on: frozenset[str] = frozenset()) -> tuple[int, str]:
    if not isinstance(data, dict) or "SchemaVersion" not in data or "ArtifactName" not in data:
        raise LookupError("not a trivy image report")
    if subject and subject not in data["ArtifactName"]:
        raise LookupError(f"report is for {data['ArtifactName']}, expected {subject}")
    if "Metadata" not in data or "OS" not in data.get("Metadata", {}):
        raise LookupError("trivy detected no operating system, so no package scan happened")
    results = data.get("Results") or []
    if not any(r.get("Class") == "os-pkgs" or r.get("Type") for r in results):
        raise LookupError("trivy produced no scan results")
    vulns = [v for r in results for v in (r.get("Vulnerabilities") or [])]
    if not fail_on:
        return len(vulns), f"{data['ArtifactName']}: {len(results)} targets, {len(vulns)} vulnerabilities"
    gated = [v for v in vulns if str(v.get("Severity", "UNKNOWN")).upper() in fail_on]
    by_sev: dict[str, int] = {}
    for v in vulns:
        sev = str(v.get("Severity", "UNKNOWN")).upper()
        by_sev[sev] = by_sev.get(sev, 0) + 1
    return len(gated), (f"{data['ArtifactName']}: {len(results)} targets, {len(vulns)} vulnerabilities {by_sev}, "
                        f"{len(gated)} at {'/'.join(sorted(fail_on))}")


def annotate_trivy(data, fail_on: frozenset[str]) -> None:
    """Expose release-blocking package records without including arbitrary scanner descriptions."""
    records = [
        {
            "class": result.get("Class"),
            "type": result.get("Type"),
            "id": vuln.get("VulnerabilityID"),
            "severity": vuln.get("Severity"),
            "package": vuln.get("PkgName"),
            "installed": vuln.get("InstalledVersion"),
            "fixed": vuln.get("FixedVersion") or None,
        }
        for result in data["Results"]
        for vuln in result.get("Vulnerabilities") or []
        if not fail_on or str(vuln.get("Severity", "UNKNOWN")).upper() in fail_on
    ]
    # Keep each annotation small and preserve escaped data in the workflow command protocol.
    for offset in range(0, len(records), 25):
        payload = json.dumps(records[offset:offset + 25], separators=(",", ":")).replace("%", "%25")
        print(f"::error title=Trivy release findings::{payload}")


def trivy_db(data, subject: str | None, minimum: int) -> tuple[int, str]:
    """Trivy DB metadata.json: proves a database was downloaded and records when it was built."""
    if not isinstance(data, dict) or data.get("Version") != 2:
        raise LookupError("not a Trivy DB metadata file (Version 2 expected)")
    missing = [k for k in ("UpdatedAt", "NextUpdate", "DownloadedAt") if not data.get(k)]
    if missing:
        raise LookupError(f"Trivy DB metadata lacks {', '.join(missing)}")
    return 0, f"Trivy DB v{data['Version']}: UpdatedAt {data['UpdatedAt']}, NextUpdate {data['NextUpdate']}, DownloadedAt {data['DownloadedAt']}"


def cyclonedx(data, subject: str | None, minimum: int) -> tuple[int, str]:
    if not isinstance(data, dict) or data.get("bomFormat") != "CycloneDX":
        raise LookupError("not a CycloneDX document")
    comps = data.get("components") or []
    if len(comps) < minimum:
        raise LookupError(f"SBOM has {len(comps)} components, at least {minimum} expected")
    return 0, f"CycloneDX {data.get('specVersion')}: {len(comps)} components"


def pip_audit(data, subject: str | None, minimum: int) -> tuple[int, str]:
    deps = data.get("dependencies") if isinstance(data, dict) else None
    if not deps or len(deps) < minimum:
        raise LookupError(f"pip-audit checked {len(deps or [])} packages, at least {minimum} expected")
    n = sum(len(d.get("vulns", [])) for d in deps)
    return n, f"pip-audit: {len(deps)} packages, {n} vulnerabilities"


def npm_audit(data, subject: str | None, minimum: int) -> tuple[int, str]:
    meta = data.get("metadata") if isinstance(data, dict) else None
    vulns = (meta or {}).get("vulnerabilities")
    total = ((meta or {}).get("dependencies") or {}).get("total", 0)
    if vulns is None or total < minimum:
        raise LookupError(f"npm audit did not report on the dependency tree (dependencies={total}, need {minimum})")
    n = sum(v for k, v in vulns.items() if k != "total")
    return n, f"npm audit: {total} dependencies, {n} vulnerabilities"


def gitleaks(data, subject: str | None, minimum: int) -> tuple[int, str]:
    if not isinstance(data, list):
        raise LookupError("gitleaks report is not a JSON array")
    return len(data), f"gitleaks: {len(data)} leaks"


KINDS = {"trivy": trivy, "trivy-db": trivy_db, "cyclonedx": cyclonedx, "pip-audit": pip_audit, "npm-audit": npm_audit, "gitleaks": gitleaks}


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("kind", choices=sorted(KINDS))
    ap.add_argument("report")
    ap.add_argument("--subject")
    ap.add_argument("--min", type=int, default=1)
    ap.add_argument("--fail-on", default="", help="trivy only: comma separated failing severities, default every severity")
    ap.add_argument("--annotate", action="store_true", help="trivy only: annotate gated findings in GitHub Actions")
    a = ap.parse_args(argv)
    fail_on = frozenset(x.strip().upper() for x in a.fail_on.split(",") if x.strip())
    if (fail_on or a.annotate) and a.kind != "trivy":
        ap.error("--fail-on and --annotate apply to trivy only")
    try:
        data = _load(a.report)
        count, line = trivy(data, a.subject, a.min, fail_on) if a.kind == "trivy" else KINDS[a.kind](data, a.subject, a.min)
    except LookupError as exc:
        print(f"NOT RUN: {exc}")
        return 2
    print(line)
    if count and a.annotate:
        annotate_trivy(data, fail_on)
    return 1 if count else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
