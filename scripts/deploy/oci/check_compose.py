"""Verify the rendered OCI L1 Compose model without disclosing its configuration."""
import json
import sys
from collections.abc import Mapping
from typing import Any


def check(config: Mapping[str, Any]) -> str | None:
    services = config["services"]
    ports = [(name, port) for name, service in services.items() for port in service.get("ports", [])]
    if (
        len(ports) != 1
        or ports[0][0] != "caddy"
        or ports[0][1].get("host_ip") != "127.0.0.1"
        or str(ports[0][1].get("published")) != "8080"
        or ports[0][1].get("target") != 8080
        or ports[0][1].get("protocol", "tcp") != "tcp"
        or any(service.get("network_mode") == "host" for service in services.values())
    ):
        return "the Compose model must publish only Caddy on 127.0.0.1:8080/TCP"
    if any(service.get("platform") not in (None, "linux/arm64", "linux/arm64/v8") for service in services.values()):
        return "the Compose model must use native ARM64 platforms"
    return None


def main() -> int:
    try:
        error = check(json.load(sys.stdin))
    except (AttributeError, KeyError, TypeError, ValueError):
        error = "the Compose model is missing or malformed"
    if error:
        print(f"oci-bootstrap: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
