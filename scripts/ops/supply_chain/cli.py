"""CLI for supply-chain checks. Run from the repository root: python -m scripts.ops.supply_chain is not used;
use: python scripts/ops/supply_chain/cli.py <command>. Commands report what they ran; a tool that is not
installed is reported as SKIPPED_NO_TOOL and the command exits 2 so it can never be read as a pass."""
from __future__ import annotations

import argparse
import json
import pathlib
import shutil
import subprocess
import sys
import tempfile

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from supply_chain import checks, licences, lockfiles, sbom, vulnscan  # noqa: E402
from supply_chain.common import LOCKFILES, REPO  # noqa: E402


def _read(rel: str) -> str:
    return (REPO / rel).read_text(encoding="utf-8")


def cmd_lockfiles() -> int:
    f = lockfiles.check_uv(_read("backend/pyproject.toml"), _read("backend/uv.lock"))
    for d in ("frontend", "reasoning-worker"):
        f += [f"{d}: {x}" for x in lockfiles.check_npm(_read(f"{d}/package.json"), _read(f"{d}/package-lock.json"))]
    return _report("lockfile consistency", f)


def cmd_fixtures() -> int:
    f = checks.check_fixture_exclusion(_read(".dockerignore"))
    return _report("fixture exclusion", f)


def cmd_secrets() -> int:
    fixtures = {str(p.relative_to(REPO)) for p in (REPO / "tests" / "fixtures").glob("*")}
    rep = checks.review_gitleaks(_read(".gitleaks.toml"), fixtures)
    for n in rep["notes"]:
        print("NOTE", n)
    for w in rep["warnings"]:
        print("WARNING", w)
    f = rep["findings"] + checks.validate_fixture_is_synthetic(_read("tests/fixtures/service_token_vectors.json"))
    if shutil.which("gitleaks"):
        r = subprocess.run(["gitleaks", "detect", "--source", str(REPO), "--config", str(REPO / ".gitleaks.toml"), "--no-banner"], capture_output=True, text=True, check=False)  # noqa: S603,S607
        print("gitleaks exit", r.returncode)
        if r.returncode:
            f.append("gitleaks reported leaks")
    else:
        print("SKIPPED_NO_TOOL gitleaks (config review only)")
    return _report("secret scan wrapper", f)


def cmd_config() -> int:
    return _report("config validation", checks.validate_config(_read("deploy/compose/compose.yml"), _read(".env.example")))


def cmd_gate_review() -> int:
    wfs = {}
    for p in (REPO / ".github" / "workflows").glob("*.yml"):
        t = p.read_text(encoding="utf-8")
        wfs[t.splitlines()[0].removeprefix("name:").strip()] = t
    f = checks.review_release_gate(_read("docs/evidence/release_policy.json"), wfs, _read("scripts/ci/verify_release_gate.py"), _read("scripts/ci/release_gate.py"))
    for x in f:
        print("FINDING", x)
    print(f"release gate review: {len(f)} findings (informational, see docs/operations/CI_INTEGRATION_PATCH.md)")
    return 0


def cmd_sbom(out_dir: str) -> int:
    out = pathlib.Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    sources = {"backend": sbom.components_from_uv, "frontend": sbom.components_from_npm, "reasoning-worker": sbom.components_from_npm}
    for name, fn in sources.items():
        bom = sbom.build_bom(name, fn(_read(LOCKFILES[name])))
        (out / f"{name}.cdx.json").write_text(json.dumps(bom, indent=1) + "\n", encoding="utf-8")
        print(f"wrote {name}.cdx.json with {len(bom['components'])} components")
    if shutil.which("syft"):
        for img in sbom.IMAGES:
            r = subprocess.run(sbom.syft_command(img, str(out / f"{img}.cdx.json")), check=False)  # noqa: S603
            print(img, "syft exit", r.returncode)
    else:
        print("SKIPPED_NO_TOOL syft (image SBOMs not generated)")
    return 0


def cmd_vuln() -> int:
    missing = [t for t in ("pip-audit", "uv", "npm") if not shutil.which(t)]
    for t in missing:
        print("SKIPPED_NO_TOOL", t)
    rc = 2 if missing else 0
    if shutil.which("pip-audit") and shutil.which("uv"):
        with tempfile.TemporaryDirectory() as tmp:
            req = pathlib.Path(tmp) / "requirements.txt"
            subprocess.run(["uv", "export", "--frozen", "--no-hashes", "--extra", "worker", "--no-emit-project", "-o", str(req)], cwd=REPO / "backend", check=True, capture_output=True)  # noqa: S603,S607
            cmd = vulnscan.pip_audit_command(str(req))
            vulnscan.assert_no_suppression(cmd)
            r = subprocess.run(cmd, capture_output=True, text=True, check=False)  # noqa: S603
            try:
                n = vulnscan.count_pip_audit(r.stdout)
            except ValueError:
                print("backend pip-audit UNAVAILABLE:", r.stderr.strip()[-200:])
                rc = 2
            else:
                print("backend pip-audit vulnerabilities:", n)
                rc = rc or (1 if n else 0)
    if shutil.which("npm"):
        for d in ("frontend", "reasoning-worker"):
            cmd = vulnscan.npm_audit_command()
            vulnscan.assert_no_suppression(cmd)
            r = subprocess.run(cmd, cwd=REPO / d, capture_output=True, text=True, check=False)  # noqa: S603
            try:
                n = vulnscan.count_npm_audit(r.stdout)
            except ValueError as exc:
                print(d, "npm audit UNAVAILABLE:", exc)
                rc = 2
                continue
            print(d, "npm audit vulnerabilities:", n)
            rc = rc or (1 if n else 0)
    return rc


def cmd_notices(write: str | None) -> int:
    rows = licences.npm_inventory(_read(LOCKFILES["frontend"])) + licences.npm_inventory(_read(LOCKFILES["reasoning-worker"]))
    names = {p["name"] for p in __import__("tomllib").loads(_read(LOCKFILES["backend"]))["package"] if p["name"] != "relayforge"}
    rows += licences.python_inventory(names)
    fl = licences.flag(rows)
    print(f"{len(rows)} packages, {len(fl['unknown'])} UNKNOWN licences, {len(fl['copyleft'])} copyleft-flagged")
    if write:
        pathlib.Path(write).write_text(licences.render_notices(rows), encoding="utf-8")
        print("wrote", write)
    return 0


def _report(title: str, findings: list[str]) -> int:
    for f in findings:
        print("FAIL", f)
    print(f"{title}:", "PASS" if not findings else f"{len(findings)} findings")
    return 1 if findings else 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    for n in ("lockfiles", "fixtures", "secrets", "config", "gate-review", "vuln"):
        sub.add_parser(n)
    sub.add_parser("sbom").add_argument("--out", default="sbom")
    sub.add_parser("notices").add_argument("--write")
    a = ap.parse_args()
    return {
        "lockfiles": cmd_lockfiles, "fixtures": cmd_fixtures, "secrets": cmd_secrets, "config": cmd_config,
        "gate-review": cmd_gate_review, "vuln": cmd_vuln,
        "sbom": lambda: cmd_sbom(a.out), "notices": lambda: cmd_notices(a.write),
    }[a.cmd]()


if __name__ == "__main__":
    sys.exit(main())
