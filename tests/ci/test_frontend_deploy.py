"""Static checks for the production frontend image, its Compose service and the Caddy routing."""
import pathlib
import re
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[2]
DOCKERFILE = (ROOT / "deploy/docker/frontend.Dockerfile").read_text()
IGNORE = (ROOT / "deploy/docker/frontend.Dockerfile.dockerignore").read_text()
NGINX = (ROOT / "deploy/frontend/nginx.conf").read_text()
CADDY = (ROOT / "deploy/caddy/Caddyfile").read_text()
COMPOSE = (ROOT / "deploy/compose/compose.yml").read_text()


def service(name: str) -> str:
    m = re.search(rf"(?ms)^  {re.escape(name)}:\n(.*?)(?=^  \S|\Z)", COMPOSE)
    assert m, name
    return m.group(1)


class FrontendDeploy(unittest.TestCase):
    def test_frozen_install_and_multistage(self):
        self.assertIn("npm ci --ignore-scripts", DOCKERFILE)
        self.assertEqual(len(re.findall(r"(?m)^FROM ", DOCKERFILE)), 2)
        runtime = DOCKERFILE.split("AS runtime")[1]
        self.assertIn("COPY --from=build /app/dist", runtime)
        self.assertNotIn("node", runtime.split("COPY")[0])
        self.assertIn("USER 101", runtime)
        self.assertNotRegex(DOCKERFILE, r"(?i)npm (run )?(dev|start)|vite\s*$")

    def test_context_excludes_sources_not_needed_and_secrets(self):
        self.assertTrue(IGNORE.startswith("**"))
        for token in ("node_modules", "e2e", ".env"):
            self.assertIn(token, IGNORE)

    def test_compose_service(self):
        s = service("frontend")
        self.assertIn("profiles: [app]", s)
        self.assertIn("networks: [app]", s)
        self.assertIn("healthcheck:", s)
        self.assertNotIn("secrets:", s)
        self.assertNotIn("ports:", s)

    def test_caddy_routes_and_sse(self):
        self.assertRegex(CADDY, r"@api path /v1/\* /auth/\* /health/\*")
        self.assertIn("reverse_proxy frontend:8080", CADDY)
        api = CADDY.split("handle @api")[1].split("}")[0]
        self.assertIn("flush_interval -1", api)
        self.assertIn("frame-ancestors 'none'", CADDY)
        self.assertNotIn("unsafe-eval", CADDY)
        self.assertNotRegex(CADDY, r"script-src[^;\"]*unsafe-inline")

    def test_nginx_spa_cache_and_readonly_paths(self):
        self.assertIn("try_files $uri /index.html", NGINX)
        self.assertIn("immutable", NGINX)
        self.assertIn("pid /tmp/nginx.pid", NGINX)
        self.assertRegex(NGINX, r"\(v1\|auth\|health\|dex\)")


if __name__ == "__main__":
    unittest.main()
