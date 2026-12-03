"""FEAT-002: ci-supply-chain wiring, tool-executed proofs and image content rules (the workflow itself runs only in GitHub Actions)."""
import json
import pathlib
import re
import subprocess
import sys
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[2]
CI = ROOT / "scripts" / "ci"
WF = (ROOT / ".github/workflows/ci-supply-chain.yml").read_text(encoding="utf-8")
sys.path.insert(0, str(CI))
import verify_image_content as vic  # noqa: E402
import verify_supply_chain_evidence as vse  # noqa: E402


def run(script: str, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(CI / script), *args], capture_output=True, text=True, check=False)  # noqa: S603


def write(tmp: str, name: str, data) -> str:
    p = pathlib.Path(tmp) / name
    p.write_text(data if isinstance(data, str) else json.dumps(data), encoding="utf-8")
    return str(p)


class WorkflowWiring(unittest.TestCase):
    def test_all_workflow_actions_are_pinned_to_a_sha_with_version_comment(self):
        for wf in sorted((ROOT / ".github/workflows").glob("*.yml")):
            for line in wf.read_text(encoding="utf-8").splitlines():
                m = re.search(r"uses:\s*(\S+)", line)
                if m and not m.group(1).startswith("./"):
                    with self.subTest(wf=wf.name, uses=m.group(1)):
                        self.assertRegex(line, r"@[0-9a-f]{40} # v\d+\.\d+\.\d+")

    def test_every_job_has_a_timeout_and_read_only_token(self):
        self.assertIn("permissions:\n  contents: read", WF)
        jobs = WF.split("\njobs:\n", 1)[1]
        names = re.findall(r"^  ([a-z-]+):\s*$", jobs, flags=re.M)
        self.assertEqual(names, ["trivy-db", "images", "python-audit", "npm-audit", "secrets", "licences", "evidence"])
        self.assertEqual(len(re.findall(r"timeout-minutes:", jobs)), len(names))

    def test_the_five_images_are_built_from_their_dockerfiles(self):
        for image, dockerfile in (("relayforge-api", "backend"), ("relayforge-worker", "backend"), ("relayforge-frontend", "frontend"),
                                  ("relayforge-caddy", "caddy"), ("relayforge-gateway", "gateway")):
            with self.subTest(image=image):
                self.assertRegex(WF, rf"image: {image}, dockerfile: deploy/docker/{dockerfile}\.Dockerfile")
        self.assertIn('roles: "api relay"', WF)

    def test_downloaded_tools_are_checked_by_sha256_and_version(self):
        for tool in ("SYFT", "TRIVY", "GITLEAKS"):
            self.assertRegex(WF, rf"{tool}_SHA256: [0-9a-f]{{64}}")
            self.assertIn(f'${{{tool}_SHA256}}  ', WF)
        self.assertEqual(WF.count("sha256sum -c -"), 4)  # trivy is installed in trivy-db and in images
        self.assertRegex(WF, r"PIP_AUDIT_VERSION: \"\d+\.\d+\.\d+\"")

    def test_each_tool_run_is_followed_by_a_report_check(self):
        for kind in ("trivy", "cyclonedx", "pip-audit", "npm-audit", "gitleaks"):
            with self.subTest(kind=kind):
                self.assertRegex(WF, rf"verify_scan_report\.py {kind} ")
        self.assertIn("verify_image_content.py", WF)
        self.assertIn("verify_supply_chain_evidence.py", WF)

    def test_no_suppression_and_no_swallowed_failures(self):
        for bad in ("trivyignore", "--severity", "--ignore-unfixed", "continue-on-error", "|| true", "--audit-level"):
            self.assertNotIn(bad, WF)
        self.assertIsNone(re.search(r"--ignore(?!d)", WF))
        # a scanner exit code is deliberately set aside (set +e) only where the report check follows in the same step
        for block in re.findall(r"set \+e\n(.*?)set -e\n(.*?)\n", WF, flags=re.S):
            self.assertIn("verify_scan_report.py", block[1])

    def test_trivy_gate_is_documented_severity_without_unfixed_filter(self):
        self.assertIn('TRIVY_FAIL_ON: "CRITICAL,HIGH"', WF)
        self.assertIn('--fail-on "$TRIVY_FAIL_ON"', WF)

    def test_evidence_is_uploaded_even_when_a_scan_fails(self):
        self.assertEqual(WF.count("if: always()"), 11)
        self.assertEqual(WF.count("if-no-files-found: error"), 8)


class TrivyDb(unittest.TestCase):
    """The DB is downloaded once, passed to the image scans, and its absence still fails them."""

    def test_db_job_downloads_with_fallback_repositories_and_bounded_retry_of_the_download_only(self):
        job = WF.split("  trivy-db:\n", 1)[1].split("\n  images:\n", 1)[0]
        self.assertIn('TRIVY_DB_REPOSITORIES: "ghcr.io/aquasecurity/trivy-db:2,mirror.gcr.io/aquasec/trivy-db:2"', WF)
        self.assertIn('--download-db-only --cache-dir trivy-cache --db-repository "$TRIVY_DB_REPOSITORIES"', job)
        self.assertIn("for attempt in 1 2 3", job)
        self.assertNotIn("trivy image --exit-code", job)
        self.assertIn("test -n \"$ok\" ||", job)
        self.assertIn("trivy-db-metadata.json", job)
        self.assertIn("trivy version --format json", job)
        self.assertIn("name: trivy-db", job)
        self.assertIn("name: supply-trivy-db", job)

    def test_image_scans_use_the_shared_db_and_fail_without_it(self):
        images = WF.split("\n  images:\n", 1)[1].split("\n  python-audit:\n", 1)[0]
        self.assertIn("needs: [trivy-db]", images)
        self.assertEqual(images.count("--skip-db-update --cache-dir trivy-cache"), 1)
        self.assertIn("--skip-db-update --cache-dir trivy-cache", images)
        self.assertIn("name: trivy-db\n          path: trivy-cache/db", images)
        self.assertIn("test -s trivy-cache/db/trivy.db ||", images)
        self.assertIn("verify_scan_report.py trivy-db", images)
        self.assertNotIn("--download-db-only", images)
        # the scan itself is not retried
        self.assertNotRegex(images, r"for attempt|until |retry")

    def test_evidence_job_waits_for_the_db_job(self):
        self.assertIn("needs: [trivy-db, images, python-audit, npm-audit, secrets, licences]", WF)

    def test_db_metadata_verdicts(self):
        meta = {"Version": 2, "UpdatedAt": "2025-01-01T00:00:00Z", "NextUpdate": "2025-01-02T00:00:00Z", "DownloadedAt": "2025-01-01T01:00:00Z"}
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(run("verify_scan_report.py", "trivy-db", write(d, "ok.json", meta)).returncode, 0)
            self.assertEqual(run("verify_scan_report.py", "trivy-db", f"{d}/none.json").returncode, 2)
            self.assertEqual(run("verify_scan_report.py", "trivy-db", write(d, "v.json", {**meta, "Version": 1})).returncode, 2)
            self.assertEqual(run("verify_scan_report.py", "trivy-db", write(d, "n.json", {**meta, "NextUpdate": ""})).returncode, 2)


class ScanReports(unittest.TestCase):
    def test_missing_empty_and_wrong_reports_are_exit_2(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(run("verify_scan_report.py", "trivy", f"{d}/none.json").returncode, 2)
            self.assertEqual(run("verify_scan_report.py", "gitleaks", write(d, "e.json", "")).returncode, 2)
            self.assertEqual(run("verify_scan_report.py", "gitleaks", write(d, "o.json", {})).returncode, 2)
            self.assertEqual(run("verify_scan_report.py", "pip-audit", write(d, "p.json", {"dependencies": []})).returncode, 2)
            self.assertEqual(run("verify_scan_report.py", "npm-audit", write(d, "n.json", {"error": {"code": "ENOTFOUND"}})).returncode, 2)
            self.assertEqual(run("verify_scan_report.py", "cyclonedx", write(d, "c.json", {"bomFormat": "CycloneDX", "components": []}), "--min", "3").returncode, 2)

    def test_trivy_report_verdicts(self):
        base = {"SchemaVersion": 2, "ArtifactName": "relayforge-api", "Metadata": {"OS": {"Family": "debian"}},
                "Results": [{"Class": "os-pkgs", "Type": "debian", "Vulnerabilities": []}]}
        dirty = json.loads(json.dumps(base))
        dirty["Results"][0]["Vulnerabilities"] = [{"VulnerabilityID": "CVE-0000-0000", "Severity": "LOW"}]
        no_os = {k: v for k, v in base.items() if k != "Metadata"}
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(run("verify_scan_report.py", "trivy", write(d, "a.json", base), "--subject", "relayforge-api").returncode, 0)
            self.assertEqual(run("verify_scan_report.py", "trivy", write(d, "b.json", dirty)).returncode, 1)
            # severity gate: LOW only passes at CRITICAL,HIGH; unfixed HIGH and CRITICAL fail; the default gate is every severity
            self.assertEqual(run("verify_scan_report.py", "trivy", write(d, "g.json", dirty), "--fail-on", "CRITICAL,HIGH").returncode, 0)
            high = json.loads(json.dumps(base))
            high["Results"][0]["Vulnerabilities"] = [{"VulnerabilityID": "CVE-0000-0001", "Severity": "HIGH"}]
            self.assertEqual(run("verify_scan_report.py", "trivy", write(d, "h.json", high), "--fail-on", "CRITICAL,HIGH").returncode, 1)
            self.assertEqual(run("verify_scan_report.py", "trivy", write(d, "i.json", no_os), "--fail-on", "CRITICAL,HIGH").returncode, 2)
            self.assertEqual(run("verify_scan_report.py", "trivy", write(d, "c.json", no_os)).returncode, 2)
            self.assertEqual(run("verify_scan_report.py", "trivy", write(d, "d.json", base), "--subject", "relayforge-worker").returncode, 2)

    def test_audit_and_leak_verdicts(self):
        with tempfile.TemporaryDirectory() as d:
            deps = [{"name": f"p{i}", "version": "1", "vulns": []} for i in range(5)]
            self.assertEqual(run("verify_scan_report.py", "pip-audit", write(d, "a.json", {"dependencies": deps}), "--min", "5").returncode, 0)
            deps[0]["vulns"] = [{"id": "PYSEC-0"}]
            self.assertEqual(run("verify_scan_report.py", "pip-audit", write(d, "b.json", {"dependencies": deps}), "--min", "5").returncode, 1)
            npm = {"metadata": {"vulnerabilities": {"low": 0, "high": 0, "total": 0}, "dependencies": {"total": 12}}}
            self.assertEqual(run("verify_scan_report.py", "npm-audit", write(d, "c.json", npm), "--min", "10").returncode, 0)
            npm["metadata"]["vulnerabilities"]["low"] = 1
            self.assertEqual(run("verify_scan_report.py", "npm-audit", write(d, "d.json", npm), "--min", "10").returncode, 1)
            self.assertEqual(run("verify_scan_report.py", "gitleaks", write(d, "e.json", [])).returncode, 0)
            self.assertEqual(run("verify_scan_report.py", "gitleaks", write(d, "f.json", [{"RuleID": "x"}])).returncode, 1)

    def test_trivy_annotates_only_gated_package_metadata_and_still_fails(self):
        report = {
            "SchemaVersion": 2, "ArtifactName": "image", "Metadata": {"OS": {"Family": "debian"}},
            "Results": [{"Class": "os-pkgs", "Type": "debian", "Vulnerabilities": [
                {
                    "VulnerabilityID": "CVE-0000-0001", "PkgName": "ephemeral-package",
                    "Severity": "HIGH", "InstalledVersion": "1.0", "Description": "::error::ignored",
                },
                {"VulnerabilityID": "CVE-0000-0002", "Severity": "LOW"},
            ]}],
        }
        with tempfile.TemporaryDirectory() as d:
            result = run(
                "verify_scan_report.py", "trivy", write(d, "report.json", report),
                "--fail-on", "CRITICAL,HIGH", "--annotate",
            )
        self.assertEqual(result.returncode, 1)
        annotations = [line for line in result.stdout.splitlines() if line.startswith("::error")]
        self.assertEqual(len(annotations), 1)
        self.assertEqual(json.loads(annotations[0].split("::", 2)[2]), [{
            "class": "os-pkgs", "type": "debian", "id": "CVE-0000-0001",
            "severity": "HIGH", "package": "ephemeral-package", "installed": "1.0", "fixed": None,
        }])

    def test_junit_executed_check(self):
        ok = '<testsuites><testsuite tests="3" skipped="0" failures="0" errors="0"/></testsuites>'
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(run("check_junit_executed.py", f"{write(d, 'ok.xml', ok)}:3").returncode, 0)
            self.assertEqual(run("check_junit_executed.py", f"{d}/ok.xml:4").returncode, 1)
            self.assertEqual(run("check_junit_executed.py", f"{d}/absent.xml:1").returncode, 1)
            sk = ok.replace('skipped="0"', 'skipped="1"')
            self.assertEqual(run("check_junit_executed.py", f"{write(d, 'sk.xml', sk)}:1").returncode, 1)


SITE = "app/.venv/lib/python3.12/site-packages"
BASE = [f"{SITE}/fastapi/__init__.py", f"{SITE}/fastapi-0.1.dist-info/METADATA", "app/backend/migrations/env.py", *[f"etc/f{i}" for i in range(3)]]
MODEL = [f"{SITE}/en_core_web_sm-3.8.0.dist-info/METADATA", f"{SITE}/spacy-3.8.7.dist-info/METADATA"]


class ImageContent(unittest.TestCase):
    def test_api_and_relay_are_clean_without_spacy(self):
        for role in ("api", "relay"):
            self.assertEqual(vic.check_names(role, BASE), [])
            self.assertTrue(vic.check_names(role, BASE + MODEL))

    def test_worker_needs_the_model_and_spacy(self):
        self.assertEqual(vic.check_names("worker", BASE + MODEL), [])
        self.assertIn("worker: spaCy model en_core_web_sm is missing", vic.check_names("worker", BASE))

    def test_tests_docs_and_secrets_are_findings(self):
        for bad in ("app/tests/t.py", "docs/a.md", "app/.env", "app/.ci-secrets/pg_api", "app/.git/config", "evals/x.json", "run/id_rsa"):
            with self.subTest(bad=bad):
                self.assertTrue(vic.check_names("api", [*BASE, bad]))

    def test_dev_dependencies_are_findings_but_package_data_is_not(self):
        out = vic.check_names("api", [*BASE, f"{SITE}/pytest-9.0.3.dist-info/METADATA", f"{SITE}/ruff-0.6.1.dist-info/METADATA"])
        self.assertEqual(len(out), 2)
        self.assertEqual(vic.check_names("api", [*BASE, f"{SITE}/certifi/cacert.pem", f"{SITE}/pkg/tests/x.py", f"{SITE}/pkg/.env.example"]), [])

    def test_frontend_needs_assets_and_nodejs_images_ignore_node_modules(self):
        self.assertTrue(vic.check_names("frontend", ["etc/nginx/nginx.conf"]))
        self.assertEqual(vic.check_names("frontend", ["usr/share/nginx/html/index.html"]), [])
        self.assertEqual(vic.check_names("gateway", ["app/dist/main.js", "app/node_modules/x/.npmrc", "app/node_modules/x/docs/a.md"]), [])
        self.assertTrue(vic.check_names("gateway", ["app/dist/main.js", "app/test/t.js", "tests/t.js"]))

    def test_unknown_role_raises(self):
        with self.assertRaises(ValueError):
            vic.check_names("postgres", [])


class EvidenceBundle(unittest.TestCase):
    def test_complete_bundle_passes_and_gaps_fail(self):
        sha = "a" * 40
        image_id = "sha256:" + "b" * 64
        db = {
            "Version": 2, "UpdatedAt": "2026-12-03T00:00:00Z",
            "NextUpdate": "2026-12-04T00:00:00Z", "DownloadedAt": "2026-12-03T01:00:00Z",
        }
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            for rel in [f for img in vse.IMAGES for f in vse.expected(img)] + vse.EXPECTED_SINGLE:
                p = root / rel
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_text("{}", encoding="utf-8")
            for img in vse.IMAGES:
                folder = root / f"supply-{img}"
                write(str(folder), f"{img}.digest.json", {"commit": sha, "image_id": image_id})
                write(str(folder), f"{img}.cdx.json", {"metadata": {"component": {"name": img, "version": image_id}}})
                write(str(folder), f"{img}.trivy.json", {
                    "SchemaVersion": 2, "ArtifactName": image_id,
                    "Metadata": {"ImageID": image_id, "OS": {"Family": "debian"}},
                    "Results": [{"Type": "debian", "Vulnerabilities": [{"Severity": "HIGH"}]}],
                })
                write(str(folder), f"{img}.trivy-db.json", db)
            write(str(root), "supply-trivy-db/trivy-db-metadata.json", db)
            self.assertEqual(vse.verify(root, sha), [])
            output = root / "candidate-evidence.json"
            self.assertEqual(run("verify_supply_chain_evidence.py", d, sha, str(output)).returncode, 0)
            evidence = json.loads(output.read_text())
            self.assertEqual(evidence["review"], {"status": "pending"})
            self.assertEqual(evidence["vulnerabilities"], {"scanner": "trivy", "high": 5, "critical": 0})
            self.assertEqual(len(vse.verify(root, "c" * 40)), 5)
            (root / "supply-gitleaks/gitleaks.json").unlink()
            self.assertEqual(vse.verify(root, sha), ["missing or empty: supply-gitleaks/gitleaks.json"])
            folder = root / "supply-relayforge-api"
            wrong_id = "sha256:" + "d" * 64
            write(str(folder), "relayforge-api.trivy.json", {"Metadata": {"ImageID": wrong_id}})
            write(str(folder), "relayforge-api.cdx.json", {"metadata": {"component": {"name": "relayforge-worker"}}})
            write(str(folder), "relayforge-api.trivy-db.json", {**db, "UpdatedAt": "2026-11-01T00:00:00Z"})
            write(str(root), "supply-relayforge-worker/relayforge-worker.trivy.json", "not JSON")
            self.assertEqual(vse.verify(root, sha), [
                "missing or empty: supply-gitleaks/gitleaks.json",
                "relayforge-api: Trivy database metadata differs from the shared database",
                "relayforge-api: Trivy report is for a different image",
                "relayforge-api: SBOM is for a different image",
                "not a JSON object: supply-relayforge-worker/relayforge-worker.trivy.json",
            ])


if __name__ == "__main__":
    unittest.main()
