"""Checks used by scripts/demo/up.sh. Standard library only, Python 3.8 or newer.

  demo_checks.py ports <bind>                 stdin: `docker compose ps --format json`. Fails unless the only
                                              published port is Caddy's 8080 on <bind>.
  demo_checks.py issuer <expected>            stdin: the Dex discovery document. Fails unless the issuer matches.
  demo_checks.py provisioning <file> [role ...]
                                              Prints workspace_id=<id> and one `NOT_AVAILABLE <detail>` line per
                                              step the entry point reported as NOT_AVAILABLE and per demo role
                                              the entry point cannot provision yet.
Exit codes: 0 ok, 1 check failed, 2 usage.
"""
import json
import sys
from typing import Any, Dict, Iterable, List


def compose_rows(text: str) -> List[Dict[str, Any]]:
    text = text.strip()
    if not text:
        return []
    if text.startswith("["):
        return list(json.loads(text))
    return [json.loads(line) for line in text.splitlines() if line.strip()]


def unexpected_ports(rows: Iterable[Dict[str, Any]], bind: str) -> List[str]:
    bad = []
    for row in rows:
        service = row.get("Service", "?")
        for pub in row.get("Publishers") or []:
            port = pub.get("PublishedPort")
            if not port:
                continue  # an exposed container port without a host binding
            url = pub.get("URL", "")
            if service != "caddy" or port != 8080 or url not in (bind, "[" + bind + "]"):
                bad.append("%s publishes %s:%s" % (service, url, port))
    return bad


def not_available(result: Dict[str, Any], missing_roles: Iterable[str]) -> List[str]:
    lines = ["%s user: ensure-demo-workspace has no --%s-dex-user-id in this build" % (r, r) for r in missing_roles]
    for name, step in sorted((result.get("steps") or {}).items()):
        if isinstance(step, dict) and step.get("status") == "NOT_AVAILABLE":
            lines.append("%s: %s" % (name, step.get("reason", "no reason given")))
    return lines


def main(argv: List[str]) -> int:
    if len(argv) < 2:
        print(__doc__)
        return 2
    command, args = argv[1], argv[2:]
    if command == "ports" and len(args) == 1:
        bad = unexpected_ports(compose_rows(sys.stdin.read()), args[0])
        for line in bad:
            print("demo: unexpected published port: " + line, file=sys.stderr)
        return 1 if bad else 0
    if command == "issuer" and len(args) == 1:
        issuer = json.loads(sys.stdin.read()).get("issuer")
        if issuer != args[0]:
            print("demo: Dex reports issuer %r, expected %r" % (issuer, args[0]), file=sys.stderr)
            return 1
        return 0
    if command == "provisioning" and args:
        with open(args[0], encoding="utf-8") as handle:
            result = json.load(handle)
        print("workspace_id=%s" % result.get("workspace_id"))
        for line in not_available(result, args[1:]):
            print("NOT_AVAILABLE " + line)
        for name, step in sorted((result.get("steps") or {}).items()):
            if isinstance(step, dict) and step.get("status") == "NOT_ACTIVATED":
                print("NOTE %s: %s" % (name, step.get("reason", "no reason given")))
        return 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
