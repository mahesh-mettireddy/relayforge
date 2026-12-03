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
import os
import re
import sys
import time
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
            start = time.monotonic()
            try:
                doc = gw.propose(request())
            except (OSError, ValueError):
                doc = {"failure": {"code": "GATEWAY_REQUEST_FAILED"}}
            latency_ms = round((time.monotonic() - start) * 1000)
            proposal = doc.get("proposal") or {}
            try:
                after = gw.ready()
            except (OSError, ValueError):
                after = {}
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
                "latency_ms": latency_ms,
            }
            failure = doc.get("failure") or {}
            http_status = failure.get("http_status")
            if type(http_status) is int and 300 <= http_status <= 599:
                result["provider_http_status"] = http_status
            reason = failure.get("google_reason")
            if reason in (
                "API_KEY_INVALID", "API_KEY_SERVICE_BLOCKED", "SERVICE_DISABLED",
                "CONSUMER_INVALID", "BILLING_DISABLED", "RATE_LIMIT_EXCEEDED", "QUOTA_EXCEEDED",
            ):
                result["provider_google_reason"] = reason
            diagnostic = failure.get("diagnostic")
            if diagnostic in (
                "AUTHENTICATION", "PERMISSION", "MODEL_NOT_FOUND", "QUOTA_OR_RATE_LIMIT",
                "PROXY", "TLS", "DNS", "EGRESS_DENIED", "PROVIDER_REJECTED",
            ):
                result["provider_diagnostic"] = diagnostic
    if os.environ.get("GITHUB_RUN_ID"):
        result.update(
            build_sha=os.environ["GITHUB_SHA"], run_id=os.environ["GITHUB_RUN_ID"],
            run_attempt=os.environ["GITHUB_RUN_ATTEMPT"], provider="google",
        )
        model = result.get("model_id_reported")
        if model is not None and (not isinstance(model, str) or not re.fullmatch(r"gemini-[a-z0-9.-]{1,80}", model)):
            result["model_id_reported"] = None
            result["checks"]["model_id_reported"] = False
            result["status"] = "FAILED"
        for key in ("proposal_kind", "failure_code"):
            if result.get(key) is not None and not re.fullmatch(r"[A-Za-z_]{1,40}", str(result[key])):
                result[key] = None
    Path(args.out).write_text(json.dumps(result, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(f"status: {result['status']}")
    return {"PASSED": 0, "FAILED": 1}.get(result["status"], 2)


if __name__ == "__main__":
    sys.exit(main())
