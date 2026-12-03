#!/usr/bin/env python3
"""SPK-01 and SPK-07 live check (TASK-08, TASK-12). Runs only in the trusted ci-eval job.

Sends one realistic proposal request through the real gateway (which holds the provider key) and requires:
a strict proposal (status OK, one of the four kinds), provider-reported input and output tokens (ACTUAL), the
reported model id, and `provider_availability: available` on the readiness endpoint afterwards.
A typed failure is recorded as it is. Nothing is retried or repaired.

Exit status: 0 PASSED, 1 FAILED (the answer did not meet a requirement), 2 BLOCKED (no gateway with a
provider credential). The result JSON holds codes and counts only, never prompt or answer text.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import sys
import uuid
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
_spec = importlib.util.spec_from_file_location("calibrate", HERE / "token_calibration" / "calibrate.py")
if _spec is None or _spec.loader is None:
    raise ImportError("cannot load the calibration harness")
cal = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(cal)

KINDS = {"propose_action", "clarify", "finish", "replan"}


def request() -> dict[str, Any]:
    body: dict[str, Any] = cal.request_body(None)
    cap = str(uuid.uuid4())
    body["context"]["allowed_capabilities"] = [
        {
            "capability_id": cap,
            "capability_version": 1,
            "name": "ledger.read_entries",
            "input_schema": {
                "type": "object",
                "additionalProperties": False,
                "required": ["trade_ref"],
                "properties": {"trade_ref": {"type": "string"}},
            },
        }
    ]
    body["context"]["sections"] = [
        {
            "kind": "TRUSTED_INSTRUCTIONS",
            "untrusted": False,
            "text": "Find why settlement trades have no matching ledger entry. Read before concluding.",
        },
        {"kind": "TASK_STATE", "untrusted": False, "text": "Step 1 of 3. No ledger entries were read yet."},
        {
            "kind": "EVIDENCE",
            "untrusted": True,
            "text": '{"trade_ref":"TR-000123","amount":"50000.00","currency":"INR","ledger":"not found"}',
        },
    ]
    body["budget"]["max_input_tokens"] = 2048
    body["budget"]["max_output_tokens"] = 512
    return body


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--gateway-url")
    ap.add_argument("--token-secret-file")
    ap.add_argument("--subject", default="relayforge-worker")
    ap.add_argument("--issuer", default="relayforge-worker")
    ap.add_argument("--out", default="spk01-result.json")
    args = ap.parse_args(argv)
    result: dict[str, Any] = {"spike": "SPK-01", "status": "BLOCKED"}
    if args.gateway_url and args.token_secret_file and Path(args.token_secret_file).is_file():
        secret = Path(args.token_secret_file).read_bytes()
        gw = cal.Gateway(args.gateway_url, secret, args.subject, args.issuer)
        try:
            configured = gw.ready().get("provider_credential") == "configured"
        except (OSError, ValueError):
            configured = False
        if configured:
            doc = gw.propose(request())
            proposal = doc.get("proposal") or {}
            after = gw.ready()
            checks = {
                "status_ok": doc.get("status") == "OK",
                "kind_valid": proposal.get("kind") in KINDS,
                "input_tokens_actual": cal.reported(doc, "input_tokens") is not None,
                "output_tokens_actual": cal.reported(doc, "output_tokens") is not None,
                "model_id_reported": bool((doc.get("provider") or {}).get("model_id_reported")),
                "availability_available": after.get("provider_availability") == "available",
            }
            result = {
                "spike": "SPK-01",
                "status": "PASSED" if all(checks.values()) else "FAILED",
                "checks": checks,
                "failure_code": (doc.get("failure") or {}).get("code"),
                "proposal_kind": proposal.get("kind"),
                "input_tokens": cal.reported(doc, "input_tokens"),
                "output_tokens": cal.reported(doc, "output_tokens"),
                "model_id_reported": (doc.get("provider") or {}).get("model_id_reported"),
            }
    Path(args.out).write_text(json.dumps(result, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(f"status: {result['status']}")
    return {"PASSED": 0, "FAILED": 1}.get(result["status"], 2)


if __name__ == "__main__":
    sys.exit(main())
