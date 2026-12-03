"""Asserts the network and secret invariants of the rendered Compose model (DEPLOYMENT section 2, T21, T28).

Usage: docker compose -f deploy/compose/compose.yml --profile app --profile demo --profile backup config --format json | python deploy/compose/check_config.py
Needs no running containers. Runtime network probes belong to the integration tests.
"""
import json
import sys

PRIVATE = {"gateway", "worker", "relay", "api", "postgres", "temporal", "temporal-schema", "temporal-namespace", "migrate", "dex"}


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
        names = {x if isinstance(x, str) else x.get("source") for x in svcs[s].get("secrets") or []}
        if s != "worker" and names & {"pg_worker", "pg_grader", "gateway_hs256"}:
            bad.append(f"{s} mounts a worker or gateway secret")
        if names & {"pg_temporal", "pg_temporal_schema"}:
            bad.append(f"{s} mounts a Temporal database secret")
    if "temporal-namespace" in svcs:
        d = svcs["temporal-namespace"]
        if set(d.get("networks") or {}) != {"control"}:
            bad.append("temporal-namespace must be on the control network only")
        if d.get("restart") not in ("no", None):
            bad.append("temporal-namespace must be one-shot")
    for s in ("relay", "worker"):
        if s in svcs:
            dep = (svcs[s].get("depends_on") or {}).get("temporal-namespace", {})
            if dep.get("condition") != "service_completed_successfully":
                bad.append(f"{s} must wait for temporal-namespace to complete")
            if not (svcs[s].get("environment") or {}).get("TEMPORAL_NAMESPACE"):
                bad.append(f"{s} must set TEMPORAL_NAMESPACE explicitly")
    for s, d in svcs.items():
        oneshot = (d.get("labels") or {}).get("relayforge.lifecycle") == "oneshot"
        if s in ("temporal-schema", "temporal-namespace", "migrate") and not oneshot:
            bad.append(f"{s} must be labelled relayforge.lifecycle=oneshot so compose_up.py runs it outside --wait")
        if oneshot and d.get("restart") not in ("no", None):
            bad.append(f"{s} is a one-shot and must not restart")
        if not oneshot and d.get("restart") in ("no", None):
            bad.append(f"{s} is long-running and needs a restart policy, or must be labelled one-shot")
    if "temporal-namespace" in svcs:
        if (svcs["temporal-namespace"].get("depends_on") or {}).get("temporal", {}).get("condition") != "service_healthy":
            bad.append("temporal-namespace must wait for temporal to be healthy")
    # Backup role (TASK-47): pg_backup and backup_key belong to the one-shot `backup` service only. The postgres
    # service also mounts pg_backup, because its init script creates the rf_backup role from it.
    holders = {s: {x if isinstance(x, str) else x.get("source") for x in d.get("secrets") or []} for s, d in svcs.items()}
    for s, names in holders.items():
        if "pg_backup" in names and s not in ("backup", "postgres"):
            bad.append(f"{s} mounts pg_backup; only the backup service and the postgres init may")
        if "backup_key" in names and s != "backup":
            bad.append(f"{s} mounts backup_key; only the backup service may")
    if "backup" in svcs:
        b = svcs["backup"]
        if holders["backup"] != {"pg_backup", "backup_key"}:
            bad.append(f"backup must mount exactly pg_backup and backup_key, got {sorted(holders['backup'])}")
        if set(b.get("networks") or {}) != {"data"}:
            bad.append("backup must be on the data network only")
        if list(b.get("profiles") or []) != ["backup"]:
            bad.append("backup must belong to the backup profile only")
        if (b.get("labels") or {}).get("relayforge.lifecycle") != "oneshot":
            bad.append("backup must be a one-shot")
        for v in b.get("volumes") or []:
            if v.get("type") == "bind":
                bad.append("backup must write to a named volume, not a bind mount")
    # Host files mounted into application services (the demo's synthetic export, baseline script, evaluation
    # thresholds) must be read-only.
    for s in ("api", "relay", "worker", "gateway", "migrate"):
        for v in (svcs.get(s) or {}).get("volumes") or []:
            if v.get("type") == "bind" and not v.get("read_only"):
                bad.append(f"{s} has a writable bind mount of {v.get('source')}")
    if "api" in svcs and set(svcs["api"].get("networks") or {}) & {"control", "model-internal", "demo"}:
        bad.append("api is on control, model-internal or demo")
    if "frontend" in svcs:
        f = svcs["frontend"]
        if set(f.get("networks") or {}) != {"app"}:
            bad.append("frontend must be on the app network only")
        if f.get("secrets") or f.get("ports"):
            bad.append("frontend must mount no secrets and publish no ports")
        if not f.get("healthcheck"):
            bad.append("frontend needs a healthcheck")
    return bad


if __name__ == "__main__":
    problems = check(json.load(sys.stdin))
    print("\n".join(problems) or "ok")
    sys.exit(1 if problems else 0)
