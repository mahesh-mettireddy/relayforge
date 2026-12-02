"""Asserts the network and secret invariants of the rendered Compose model (DEPLOYMENT section 2, T21, T28).

Usage: docker compose -f deploy/compose/compose.yml --profile app --profile demo config --format json | python deploy/compose/check_config.py
Needs no running containers. Runtime network probes belong to the integration tests.
"""
import json
import sys

PRIVATE = {"gateway", "worker", "relay", "api", "postgres", "temporal", "temporal-schema", "migrate", "dex"}


def check(model: dict) -> list[str]:
    bad: list[str] = []
    nets, svcs = model.get("networks", {}), model.get("services", {})
    members = {n: {s for s, d in svcs.items() if n in (d.get("networks") or {})} for n in nets}
    for s, d in svcs.items():
        for n in d.get("networks") or {}:
            if not nets.get(n, {}).get("internal") and s in PRIVATE:
                bad.append(f"{s} is on non-internal network {n}")
        if d.get("ports") and s != "caddy":
            bad.append(f"{s} publishes ports")
        if "ALL" not in (d.get("cap_drop") or []):
            bad.append(f"{s} does not drop all capabilities")
        if not (d.get("mem_limit") or d.get("deploy", {}).get("resources")):
            bad.append(f"{s} has no memory limit")
    if "egress-proxy" in svcs and members.get("model-egress", set()) != {"egress-proxy"}:
        bad.append(f"model-egress members must be exactly egress-proxy, got {sorted(members.get('model-egress', []))}")
    if "gateway" in svcs:
        extra = set(svcs["gateway"].get("networks") or {}) - {"model-internal", "obs"}
        if extra:
            bad.append(f"gateway has routes to {sorted(extra)}")
    for s in ("api", "relay", "worker", "migrate"):
        if s not in svcs:
            continue
        sec = set(svcs[s].get("secrets") or [])
        names = {x if isinstance(x, str) else x.get("source") for x in sec}
        if s != "worker" and names & {"pg_worker", "pg_grader", "gateway_hs256"}:
            bad.append(f"{s} mounts a worker or gateway secret")
        if names & {"pg_temporal", "pg_temporal_schema"}:
            bad.append(f"{s} mounts a Temporal database secret")
    if "api" in svcs and set(svcs["api"].get("networks") or {}) & {"control", "model-internal", "demo"}:
        bad.append("api is on control, model-internal or demo")
    return bad


if __name__ == "__main__":
    problems = check(json.load(sys.stdin))
    print("\n".join(problems) or "ok")
    sys.exit(1 if problems else 0)
