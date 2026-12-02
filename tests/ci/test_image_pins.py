"""Every image in deploy/docker/*.Dockerfile is pinned by digest, and the Trivy gate has no ignore mechanism."""
import pathlib
import re
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[2]
DOCKERFILES = sorted((ROOT / "deploy/docker").glob("*.Dockerfile"))
PINNED = re.compile(r"^\S+:\S+@sha256:[0-9a-f]{64}$")


def external_images(text: str) -> list[str]:
    stages = set(re.findall(r"(?mi)^FROM \S+ AS (\S+)", text))
    refs = re.findall(r"(?m)^FROM (\S+)", text) + re.findall(r"(?m)^COPY --from=(\S+)", text)
    return [r for r in refs if r not in stages]


class ImagePins(unittest.TestCase):
    def test_dockerfiles_found(self):
        self.assertEqual({p.name for p in DOCKERFILES},
                         {"backend.Dockerfile", "caddy.Dockerfile", "frontend.Dockerfile", "gateway.Dockerfile"})

    def test_every_from_and_copy_from_is_tag_at_digest(self):
        for path in DOCKERFILES:
            refs = external_images(path.read_text())
            self.assertTrue(refs, path.name)
            for ref in refs:
                with self.subTest(file=path.name, ref=ref):
                    self.assertRegex(ref, PINNED)

    def test_no_eosl_bases(self):
        text = "".join(p.read_text() for p in DOCKERFILES)
        for old in ("alpine3.20", "alpine3.22", "1.27.3-alpine", "caddy:2.9.1", "22.19.0"):
            self.assertNotIn(old, text)

    def test_gateway_runtime_has_no_npm(self):
        runtime = (ROOT / "deploy/docker/gateway.Dockerfile").read_text().split("\nFROM ")[-1]
        self.assertIn("rm -rf /usr/local/lib/node_modules/npm", runtime)
        self.assertIn("/usr/local/bin/npx", runtime)

    def test_backend_base_is_trixie_and_non_root(self):
        text = (ROOT / "deploy/docker/backend.Dockerfile").read_text()
        self.assertNotIn("bookworm", text)
        self.assertEqual(len(re.findall(r"(?m)^FROM python:3\.12\.\d+-slim-trixie@sha256:", text)), 2)
        self.assertIn("--uid 10001", text)
        self.assertIn("--only-upgrade libzstd1", text)
        # packages with no fix that are neither Essential nor depended on are purged, never the shell, apt or ca-certificates
        self.assertRegex(text, r"apt-get purge -y mount login libncursesw6 \\\n")
        # libssl3t64 depends on it: purging it makes apt remove apt, coreutils and libapt-pkg7.0 (run 46901646128)
        self.assertNotRegex(re.search(r"apt-get purge[^\n]*", text).group(0), r"openssl-provider-legacy")
        self.assertNotRegex(text, r"--allow-remove-essential|--force-depends|dpkg (-P|--purge)")
        self.assertIn("--require-hashes", text)
        self.assertEqual(text.count("USER 10001"), 2)

    def test_apk_upgrades_name_packages_and_restore_non_root_user(self):
        for name in ("caddy", "frontend", "gateway"):
            text = (ROOT / f"deploy/docker/{name}.Dockerfile").read_text()
            with self.subTest(image=name):
                self.assertRegex(text, r"apk upgrade --no-cache [a-z]")
        frontend = (ROOT / "deploy/docker/frontend.Dockerfile").read_text().split("AS runtime")[-1]
        self.assertLess(frontend.index("USER root"), frontend.index("USER 101"))
        gateway = (ROOT / "deploy/docker/gateway.Dockerfile").read_text()
        self.assertLess(gateway.index("apk upgrade"), gateway.index("USER node"))

    def test_frontend_nginx_is_the_pinned_fixed_nginx_org_package(self):
        # run 46899986852: `apk upgrade nginx` did not touch the nginx.org package, so 1.30.6-r1 stayed (4 CRITICAL, 2 HIGH)
        text = (ROOT / "deploy/docker/frontend.Dockerfile").read_text()
        self.assertRegex(text, r"ARG NGINX_APK_URL=https://nginx\.org/packages/alpine/v3\.24/main/x86_64/nginx-1\.30\.(?:[8-9]|\d\d)-r\d+\.apk")
        self.assertRegex(text, r"ARG NGINX_APK_SHA256=[0-9a-f]{64}")
        self.assertIn('sha256sum -c -', text)
        self.assertIn("apk del nginx-module-xslt nginx-module-geoip nginx-module-image-filter nginx-module-njs", text)
        self.assertIn('test "$(nginx -v 2>&1)" = "nginx version: nginx/1.30.8"', text)
        self.assertIn("apk info -e nginx", text)
        self.assertRegex(text, r"apk list --installed nginx \| grep -q '\^nginx-1\.30\.8-r1 '")
        self.assertNotIn("grep -Fx", text)
        self.assertIn("rm -f /etc/nginx/conf.d/default.conf", text)
        self.assertNotRegex(text, r"apk upgrade --no-cache nginx\b")
        self.assertLess(text.index("apk add --no-cache --allow-untrusted /tmp/nginx.apk"), text.index("USER 101"))

    def test_no_trivy_ignore_files(self):
        ignored = [p for p in ROOT.rglob("*") if p.name in (".trivyignore", ".trivyignore.yaml", "trivy.yaml")
                   and not any(part in (".venv", "node_modules", ".git") for part in p.parts)]
        self.assertEqual(ignored, [])


if __name__ == "__main__":
    unittest.main()
