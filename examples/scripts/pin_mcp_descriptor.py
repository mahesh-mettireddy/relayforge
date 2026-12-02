"""Pins the descriptor hash of the example MCP tool in the demo capability definition.

  python examples/scripts/pin_mcp_descriptor.py --url http://127.0.0.1:8000/mcp \
      --secret-dir DIR --network 127.0.0.0/8 [--write]

Reads the real server's tool listing (nothing is called) and compares each pinned tool with the hash of the
listed descriptor. Without --write a mismatch exits 1. With --write the definition file is updated, which is
the reviewed step after an intended change of the server. Run it with the backend environment.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path

from relayforge.forge.mcp import list_descriptor_hashes
from relayforge.forge.netpolicy import EgressPolicy
from relayforge.infrastructure.credentials import FileSecretResolver

DEFINITION = (
    Path(__file__).resolve().parents[1] / "financial-reconciliation" / "demo" / "mcp_reference_rates.json"
)


async def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", required=True)
    ap.add_argument("--secret-dir", type=Path, required=True)
    ap.add_argument("--definition", type=Path, default=DEFINITION)
    ap.add_argument("--network", action="append", default=[], help="extra CIDR the listing may reach")
    ap.add_argument("--write", action="store_true")
    args = ap.parse_args()
    definition = json.loads(args.definition.read_text(encoding="utf-8"))
    listed = await list_descriptor_hashes(
        args.url, definition["token_secret_ref"], FileSecretResolver(args.secret_dir),
        egress=EgressPolicy.of(*definition["egress_networks"], *args.network, allow_plain_http=True),
    )
    stale = {t: h for t, h in definition["tools"].items() if listed.get(t) != h}
    missing = [t for t in stale if t not in listed]
    if missing:
        print("not listed by the server: " + ", ".join(missing), file=sys.stderr)
        return 1
    if not stale:
        print("pinned descriptor hashes match the server")
        return 0
    if not args.write:
        print("pinned hash differs from the server for: " + ", ".join(stale), file=sys.stderr)
        return 1
    definition["tools"].update({t: listed[t] for t in stale})
    args.definition.write_text(json.dumps(definition, indent=2) + "\n", encoding="utf-8")
    print("updated: " + ", ".join(stale))
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
