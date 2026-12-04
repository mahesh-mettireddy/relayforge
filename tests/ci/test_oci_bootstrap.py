"""OCI preflight safely refuses unintended network bindings and platform overrides."""
import json
import subprocess
import sys
import unittest
from ipaddress import IPv4Address
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
BOOTSTRAP = ROOT / "scripts/deploy/oci/bootstrap.sh"
CHECK = ROOT / "scripts/deploy/oci/check_compose.py"


class OciBootstrapTest(unittest.TestCase):
    def test_validated_model_allows_only_the_private_arm_demo(self):
        port = {"host_ip": "127.0.0.1", "published": "8080", "target": 8080, "protocol": "tcp"}
        caddy = {"ports": [port]}
        fixtures = (
            ({"caddy": caddy, "postgres": {"platform": "linux/arm64"}}, 0),
            ({"caddy": {"ports": [{**port, "host_ip": str(IPv4Address(0))}]}}, 1),
            ({"caddy": caddy, "postgres": {"ports": [port]}}, 1),
            ({"caddy": caddy, "worker": {"network_mode": "host"}}, 1),
            ({"caddy": caddy, "worker": {"platform": "linux/amd64"}}, 1),
        )
        for services, expected in fixtures:
            with self.subTest(services=services):
                result = subprocess.run(  # noqa: S603 (fixed interpreter and checkout script)
                    [sys.executable, str(CHECK)], input=json.dumps({"services": services}),
                    capture_output=True, text=True, check=False,
                )
                self.assertEqual(result.returncode, expected, result.stderr)

    def test_malformed_model_does_not_echo_its_contents(self):
        result = subprocess.run(  # noqa: S603 (fixed interpreter and checkout script)
            [sys.executable, str(CHECK)], input="sentinel-private-config",
            capture_output=True, text=True, check=False,
        )
        self.assertEqual(result.returncode, 1)
        self.assertNotIn("sentinel-private-config", result.stdout + result.stderr)

    def test_requires_full_reviewed_sha(self):
        result = subprocess.run(  # noqa: S603 (fixed shell, checkout script and arguments)
            ["/bin/bash", str(BOOTSTRAP), "--sha", "c38dabc"], capture_output=True, text=True, check=False,
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("full lowercase reviewed SHA", result.stderr)


if __name__ == "__main__":
    unittest.main()
