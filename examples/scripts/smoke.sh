#!/usr/bin/env bash
# Smoke test of the running example containers (test or demo profile). Run from the repository root with the
# example services up, for example in CI after:
#   docker compose up -d --build --wait example-postgres example-tickets example-mcp
# with COMPOSE_FILE=deploy/compose/compose.yml:examples/compose.demo.yml and COMPOSE_PROFILES=test.
# It talks to the services from inside their own containers because the demo network is internal.
set -euo pipefail

fail() { echo "SMOKE FAILED: $*" >&2; exit 1; }

# example-postgres: seed loaded, read-only role works with its password and cannot reach the raw table.
rows=$(docker compose exec -T example-postgres psql -U example_admin -d example -tA -c "SELECT count(*) FROM ledger_entries")
[ "$rows" = "197" ] || fail "expected 197 ledger rows, got '$rows'"
reader='PGPASSWORD="$(cat /run/secrets/example_pg_reader)" psql -h 127.0.0.1 -U example_reader -d example -tA'
view=$(docker compose exec -T example-postgres sh -c "$reader -c 'SELECT count(*) FROM settlement_ledger_v'")
[ "$view" = "197" ] || fail "reader sees '$view' rows in the approved view"
if docker compose exec -T example-postgres sh -c "$reader -c 'SELECT 1 FROM ledger_entries LIMIT 1'" >/dev/null 2>&1; then
  fail "example_reader can read the raw table"
fi
if docker compose exec -T example-postgres sh -c "$reader -c \"UPDATE settlement_ledger_v SET amount = 0\"" >/dev/null 2>&1; then
  fail "example_reader can write"
fi

# example-tickets: idempotent create, replay, conflict, disjoint scopes.
docker compose exec -T example-tickets python - <<'PY'
import json, urllib.error, urllib.request

BASE = "http://127.0.0.1:8080"
read = open("/run/secrets/example_tickets_read_token").read().strip()
write = open("/run/secrets/example_tickets_write_token").read().strip()


def call(method, path, token, body=None, key=None):
    headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}
    if key:
        headers["Idempotency-Key"] = key
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(BASE + path, data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=5) as r:
            return r.status, json.load(r), dict(r.headers)
    except urllib.error.HTTPError as e:
        return e.code, json.load(e), dict(e.headers)


payload = {"reference": "SYN-T-SMOKE", "title": "smoke ticket"}
s1, t1, _ = call("POST", "/tickets", write, payload, "smoke-key-0001")
s2, t2, h2 = call("POST", "/tickets", write, payload, "smoke-key-0001")
assert (s1, s2) == (201, 200) and t1["id"] == t2["id"], (s1, s2, t1, t2)
assert h2.get("Idempotent-Replayed") == "true", h2
assert call("POST", "/tickets", write, {**payload, "title": "other"}, "smoke-key-0001")[0] == 409
assert call("GET", f"/tickets/{t1['id']}", read)[0] == 200
assert call("GET", f"/tickets/{t1['id']}", write)[0] == 403
assert call("POST", "/tickets", read, payload, "smoke-key-0002")[0] == 403
print("example-tickets ok")
PY

# example-mcp: token required, one read-only tool.
docker compose exec -T example-mcp python - <<'PY'
import json, urllib.error, urllib.request

token = open("/run/secrets/example_mcp_token").read().strip()
init = {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
    "protocolVersion": "2025-03-26", "capabilities": {}, "clientInfo": {"name": "smoke", "version": "0"}}}


def post(headers):
    req = urllib.request.Request("http://127.0.0.1:8000/mcp", data=json.dumps(init).encode(), method="POST",
                                 headers={"Content-Type": "application/json",
                                          "Accept": "application/json, text/event-stream", **headers})
    try:
        return urllib.request.urlopen(req, timeout=5).status
    except urllib.error.HTTPError as e:
        return e.code


assert post({}) == 401
assert post({"Authorization": f"Bearer {token}"}) == 200
print("example-mcp ok")
PY
echo "smoke ok"
