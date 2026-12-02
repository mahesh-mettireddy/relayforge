#!/usr/bin/env python3
"""Token estimator calibration against provider-reported usage (SPK-07, TASK-12).

Runs only in the trusted ci-eval job, against the real gateway started with the provider key from the
`model-eval` environment. It sends one framing probe and one request per corpus sample, reads the input token
count the provider reported, and compares it with the existing estimator `RF_UTF8_BYTES_DIV3_V1`
(backend/src/relayforge/application/context/tokens.py, loaded from that file, never reimplemented).

Categories: structured JSON, multilingual text, tool schemas, and the framing overhead (system prompt, section
markers and message envelope the gateway adds around the envelope text).

Exit status:
  0  every sample has a provider-reported input count (the evidence file has the measured table)
  1  the gateway answered but at least one count was not reported (INCOMPLETE). Nothing is estimated in.
  2  BLOCKED: no gateway with a provider credential. Never a success, and no figure is written.

Usage (ci-eval): python3 scripts/eval/token_calibration/calibrate.py --gateway-url http://127.0.0.1:8081 \
    --token-secret-file .ci-secrets/gateway_hs256 --out docs/evidence/token-calibration.md
The provider key itself is never read here. Only the gateway holds it.
"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import importlib.util
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path
from types import ModuleType
from typing import Any

ROOT = Path(__file__).resolve().parents[3]
SRC = ROOT / "backend" / "src" / "relayforge"
HERE = Path(__file__).resolve().parent
STRATEGY = "RF_UTF8_BYTES_DIV3_V1"
BLOCKED, INCOMPLETE, MEASURED = "BLOCKED", "INCOMPLETE", "MEASURED"


def _load(name: str, path: Path) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise ImportError(f"cannot load {path}")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


tokens = _load("rf_tokens", SRC / "application" / "context" / "tokens.py")
service_tokens = _load("rf_service_tokens", SRC / "infrastructure" / "service_tokens.py")
if tokens.STRATEGY_BYTES_DIV3 != STRATEGY:
    raise ImportError("the backend estimator strategy changed: recalibrate deliberately")


def estimate(text: str) -> int:
    return int(tokens.estimate_bytes_div3(text))


def corpus() -> list[dict[str, Any]]:
    return list(json.loads((HERE / "corpus.json").read_text(encoding="utf-8"))["samples"])


def request_body(sample: dict[str, Any] | None) -> dict[str, Any]:
    """A valid gateway request (reasoning-worker validateProposalRequest). Synthetic identifiers only."""
    sections = [{"kind": "TASK_STATE", "untrusted": False, "text": "calibration probe"}]
    caps: list[dict[str, Any]] = []
    if sample is not None:
        if sample["category"] == "tool_schemas":
            for i, schema in enumerate(sample["schemas"]):
                caps.append(
                    {
                        "capability_id": f"cal-cap-{i}",
                        "capability_version": 1,
                        "name": f"calibration.read{i}",
                        "input_schema": schema,
                    }
                )
        else:
            sections.append({"kind": "EVIDENCE", "untrusted": True, "text": sample["text"]})
    return {
        "request_id": uuid.uuid4().hex,
        "correlation": {
            "run_id": str(uuid.uuid4()),
            "step_id": str(uuid.uuid4()),
            "plan_revision": 1,
            "trace_id": None,
        },
        "schema_id": "relayforge.proposal",
        "schema_version": 1,
        "model_profile": {"profile_id": "calibration", "fingerprint": "0" * 64},
        "context": {
            "envelope_id": "calibration",
            "envelope_hash": "0" * 64,
            "dependency_vector_hash": "0" * 64,
            "destination_class": "PUBLIC",
            "allowed_capabilities": caps,
            "sections": sections,
        },
        "budget": {"max_input_tokens": 100_000, "max_output_tokens": 64, "deadline_ms": 30_000},
    }


def measured_text(sample: dict[str, Any]) -> str:
    """The text the sample adds to the request, as the context engine would estimate it."""
    if sample["category"] == "tool_schemas":
        return json.dumps(sample["schemas"], sort_keys=True, separators=(",", ":"))
    return str(sample["text"])


class Gateway:
    def __init__(self, url: str, secret: bytes, subject: str, issuer: str) -> None:
        self.url, self.secret, self.subject, self.issuer = url.rstrip("/"), secret, subject, issuer

    def ready(self) -> dict[str, Any]:
        with urllib.request.urlopen(self.url + "/health/ready", timeout=5) as r:  # noqa: S310
            return dict(json.loads(r.read()))

    def propose(self, body: dict[str, Any]) -> dict[str, Any]:
        token = service_tokens.issue_service_token(
            self.secret,
            subject=self.subject,
            issuer=self.issuer,
            jti=uuid.uuid4().hex,
            issued_at=int(time.time()),
        )
        req = urllib.request.Request(  # noqa: S310
            self.url + "/internal/v1/proposals",
            data=json.dumps(body).encode(),
            method="POST",
            headers={"content-type": "application/json", "authorization": f"Bearer {token}"},
        )
        with urllib.request.urlopen(req, timeout=60) as r:  # noqa: S310
            return dict(json.loads(r.read()))


def reported(doc: dict[str, Any], field: str) -> int | None:
    c = (doc.get("usage") or {}).get(field) or {}
    v = c.get("value")
    return (
        v if c.get("state") == "ACTUAL" and isinstance(v, int) and not isinstance(v, bool) and v > 0 else None
    )


def measure(gw: Gateway) -> dict[str, Any]:
    probe = gw.propose(request_body(None))
    framing = reported(probe, "input_tokens")
    rows = []
    for s in corpus():
        doc = gw.propose(request_body(s))
        total = reported(doc, "input_tokens")
        text = measured_text(s)
        est = estimate(text)
        actual = None if total is None or framing is None else total - framing
        rows.append(
            {
                "id": s["id"],
                "category": s["category"],
                "bytes": len(text.encode("utf-8")),
                "estimate": est,
                "provider_input_total": total,
                "provider_marginal": actual,
                "ratio": None if actual is None or est == 0 else round(actual / est, 3),
                "under_estimate": None if actual is None else actual > est,
                "outcome": doc.get("status"),
                "failure": (doc.get("failure") or {}).get("code"),
            }
        )
    status = (
        MEASURED
        if framing is not None and all(r["provider_marginal"] is not None for r in rows)
        else INCOMPLETE
    )
    return {
        "status": status,
        "framing_input_tokens": framing,
        "model_id_reported": (probe.get("provider") or {}).get("model_id_reported"),
        "framing_estimate": estimate("calibration probe"),
        "rows": rows,
    }


def _commit() -> str:
    try:
        done = subprocess.run(  # noqa: S603
            ["git", "rev-parse", "HEAD"],  # noqa: S607
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=True,
        )
        return done.stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return "unknown"


_MEASURED = ("provider_marginal", "ratio", "under_estimate")


def _known(v: object) -> object:
    return "UNKNOWN" if v is None else v


def _corpus_sha() -> str:
    return hashlib.sha256((HERE / "corpus.json").read_bytes()).hexdigest()


def render(result: dict[str, Any], reason: str | None = None) -> str:
    when = dt.datetime.now(dt.UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    lines = [
        "# Token estimator calibration (SPK-07, TASK-12)",
        "",
        "Generated by `scripts/eval/token_calibration/calibrate.py`. Do not edit by hand.",
        "",
        f"- Status: **{result['status']}**",
        f"- Estimator: `{STRATEGY}` (backend/src/relayforge/application/context/tokens.py, unchanged)",
        f"- Commit: `{_commit()}`",
        f"- Generated at: {when}",
        f"- Corpus: `scripts/eval/token_calibration/corpus.json`, sha256 `{_corpus_sha()}`",
    ]
    if result["status"] == BLOCKED:
        lines += [
            "",
            f"Reason: {reason}",
            "",
            "No provider-reported usage exists, so no estimate-versus-actual figure is recorded. "
            "The estimator remains a heuristic and is not claimed to be an upper bound. "
            "This file is replaced by a measured table only by a trusted `ci-eval` run with the "
            "`model-eval` environment.",
        ]
        return "\n".join(lines) + "\n"
    lines += [
        f"- Model reported by the provider: `{result['model_id_reported']}`",
        f"- Framing overhead (probe request, provider input tokens): {result['framing_input_tokens']}",
        f"  (estimate of the probe's own section text: {result['framing_estimate']})",
        "",
        "Provider marginal = provider input tokens of the sample request minus the probe request. "
        "A ratio above 1 means the estimator under-counted that sample.",
        "",
        "| Sample | Category | UTF-8 bytes | Estimate | Provider marginal | Ratio | Under-estimate |",
        "|---|---|---|---|---|---|---|",
    ]
    for r in result["rows"]:
        cells = [r["id"], r["category"], r["bytes"], r["estimate"], *(_known(r[k]) for k in _MEASURED)]
        lines.append("| " + " | ".join(str(c) for c in cells) + " |")
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--gateway-url")
    ap.add_argument("--token-secret-file")
    ap.add_argument("--subject", default="relayforge-worker")
    ap.add_argument("--issuer", default="relayforge-worker")
    ap.add_argument("--out", default=str(ROOT / "docs" / "evidence" / "token-calibration.md"))
    args = ap.parse_args(argv)
    out = Path(args.out)
    reason = None
    if not args.gateway_url or not args.token_secret_file or not os.path.isfile(args.token_secret_file):
        reason = "no gateway with a provider credential was given (only the trusted ci-eval job starts one)"
    else:
        gw = Gateway(args.gateway_url, Path(args.token_secret_file).read_bytes(), args.subject, args.issuer)
        try:
            ready = gw.ready()
        except (OSError, urllib.error.URLError, ValueError):
            ready = {}
            reason = "the gateway is not reachable"
        if reason is None and ready.get("provider_credential") != "configured":
            reason = "the gateway reports no provider credential (RELAYFORGE_MODEL_API_KEY absent)"
    if reason is not None:
        out.write_text(render({"status": BLOCKED}, reason), encoding="utf-8")
        print(f"status: {BLOCKED}: {reason}")
        return 2
    result = measure(gw)
    out.write_text(render(result), encoding="utf-8")
    print(f"status: {result['status']}")
    return 0 if result["status"] == MEASURED else 1


if __name__ == "__main__":
    sys.exit(main())
