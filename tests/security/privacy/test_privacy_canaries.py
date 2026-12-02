"""T08 (TASK-24): PII canaries against the real Presidio filter, SEC-33..SEC-40.

Expectations come from SECURITY.md 9.2 and 9.3, ADR-06 and ADR-18, not from observed behaviour.
A missing Presidio or spaCy model is an error here, never a skip.
Not covered here: Temporal history, trace exporter and ticket payload sinks. Those need the running
stack and are asserted by the integration suites that own them. Not detected, by design of the
measured limits: base64 or otherwise encoded canaries and values split across fields.
"""

import asyncio
import json
import logging
import os
import pathlib
import subprocess
import sys
import tempfile
from collections import Counter
from decimal import Decimal

import pytest
from privacy_canaries import BENIGN, CANARIES, DETERMINISTIC

from relayforge.application.ports.types import FilterRequest
from relayforge.domain.ids import TenantContext
from relayforge.infrastructure.privacy import (
    DEFAULT_MODEL,
    ModelAbsentError,
    PresidioPrivacyFilter,
    PrivacyFilterError,
    build_analyzer,
)
from relayforge.infrastructure.privacy.presidio_filter import _merge, _Span

MODEL = os.environ.get("T08_MODEL", DEFAULT_MODEL)
REPORT = pathlib.Path(os.environ.get("T08_REPORT", str(pathlib.Path(tempfile.gettempdir()) / "t08-privacy-report.json")))
CTX = TenantContext(tenant_id=__import__("uuid").uuid4(), principal_id=None, request_id="t08")


@pytest.fixture(scope="module")
def pf() -> PresidioPrivacyFilter:
    return PresidioPrivacyFilter.create(MODEL)


def run(pf: PresidioPrivacyFilter, payload: dict, direction: str = "INPUT"):
    return asyncio.run(pf.filter(CTX, FilterRequest(payload=payload, direction=direction)))


def test_every_canary_is_absent_from_masked_output_and_labelled(pf):
    per_type: Counter[str] = Counter()
    detected: Counter[str] = Counter()
    leaks = []
    wrong_label = []
    for etype, template, value in CANARIES:
        text = template.format(v=value)
        counters: Counter[str] = Counter()
        masked = pf.mask_text(text, counters)
        per_type[etype] += 1
        if counters[etype]:
            detected[etype] += 1
        elif etype in DETERMINISTIC:
            wrong_label.append((etype, value, dict(counters)))
        if value in masked:
            leaks.append((etype, value))
        # Fragments of the value, such as a local part cut out of a half-masked address, also count as leaks.
        for frag in value.replace("@", " ").replace("/", " ").split():
            if len(frag) >= 8 and frag in masked:
                leaks.append((etype, frag))
    assert not leaks, f"canary survived masking: {leaks}"
    assert not wrong_label, f"deterministic canary not labelled with its own type: {wrong_label}"
    for etype in DETERMINISTIC:
        assert detected[etype] == per_type[etype]
    # PERSON uses the statistical model: reported with its denominator, but no value may leak (asserted above).
    benign_fp = []
    for text in BENIGN:
        c: Counter[str] = Counter()
        pf.mask_text(text, c)
        benign_fp += [[text, k, v] for k, v in c.items()]
    REPORT.write_text(
        json.dumps(
            {
                "model": MODEL,
                "config_fingerprint": pf.config_fingerprint,
                "recall": {e: [detected[e], per_type[e]] for e in per_type},
                "masking_leaks": 0,
                "benign_samples": len(BENIGN),
                "benign_false_positives": benign_fp,
                "limits": "Detection is imperfect. Encoded or split canaries and unlisted entity types are not covered.",
            },
            indent=2,
        )
    )


def test_non_public_tld_email_leaves_no_local_part(pf):
    out = pf.mask_text("Please write to zq.canary7731@example.test about it.")
    assert out == "Please write to <EMAIL_ADDRESS> about it."


def test_url_is_not_mislabelled_and_leaves_no_fragment(pf):
    out = pf.mask_text("See https://canary-host.example.test/path?token=abc for details.")
    assert out == "See <URL> for details."


def test_digit_runs_do_not_produce_corrupting_date_findings(pf):
    out = pf.mask_text("Card 4111 1111 1111 1111 from 203.0.113.57")
    assert "DATE_TIME" not in out
    assert "4111" not in out and "203.0.113.57" not in out


def test_nested_payload_has_no_canary_in_any_serialized_sink(pf, caplog):
    emails = [c[2] for c in CANARIES if c[0] == "EMAIL_ADDRESS"]
    payload = {
        "ticket": {"subject": f"Refund for {emails[0]}", "lines": [f"Card {CANARIES[6][2]}", "ok"]},
        "notes": [{"text": CANARIES[12][2]}, ["deep", f"mail {emails[3]}"]],
        "amount": Decimal("1234.50"),
        "currency": "USD",
        "count": 3,
        "flag": True,
        "none": None,
    }
    with caplog.at_level(logging.DEBUG):
        result = run(pf, payload, "OUTPUT")
    assert result.allowed and result.sanitized is not None
    sinks = {
        "payload_json": json.dumps(result.sanitized, default=str),
        "counters": json.dumps(dict(result.counters)),
        "logs": caplog.text,
    }
    values = [c[2] for c in CANARIES if c[0] in DETERMINISTIC]
    for name, blob in sinks.items():
        for v in values:
            assert v not in blob, f"canary {v!r} leaked into {name}"
    assert all(isinstance(v, int) for v in result.counters.values())


def test_exact_decimal_amounts_and_currency_survive(pf):
    result = run(pf, {"amount": Decimal("1234.50"), "currency": "USD", "n": 7, "ratio": 0.25})
    assert result.sanitized == {"amount": Decimal("1234.50"), "currency": "USD", "n": 7, "ratio": 0.25}
    assert isinstance(result.sanitized["amount"], Decimal)  # type: ignore[index]
    text = pf.mask_text("Refund 1234.50 USD for order 10482.")
    assert "1234.50" in text and "USD" in text


@pytest.mark.parametrize(
    "payload,reason",
    [
        ({"blob": b"\x00\x01binary"}, "blocked.unsupported_type"),
        ({"x": {"zq.canary7731@example.test": 1}}, "blocked.sensitive_key"),
        ({"x": object()}, "blocked.unsupported_type"),
    ],
)
def test_unknown_content_and_sensitive_keys_are_blocked(pf, payload, reason):
    result = run(pf, payload)
    assert not result.allowed and result.sanitized is None
    assert dict(result.counters) == {reason: 1}


def test_excess_depth_is_blocked(pf):
    deep: dict = {"v": "x"}
    for _ in range(40):
        deep = {"k": deep}
    assert not run(pf, deep).allowed


def test_unknown_direction_fails_closed(pf):
    with pytest.raises(PrivacyFilterError):
        run(pf, {"a": "b"}, "SIDEWAYS")


def test_merge_unions_overlaps_so_no_fragment_remains():
    spans = [_Span(0, 10, "PHONE_NUMBER", 0.4), _Span(5, 20, "US_SSN", 0.85), _Span(30, 32, "URL", 0.9)]
    merged = _merge(spans)
    assert [(s.start, s.end, s.entity_type) for s in merged] == [(0, 20, "US_SSN"), (30, 32, "URL")]


def test_model_absent_fails_closed_without_download(monkeypatch):
    import spacy.cli

    def no_download(*a, **k):
        raise AssertionError("runtime model download attempted")

    monkeypatch.setattr(spacy.cli, "download", no_download)
    with pytest.raises(ModelAbsentError):
        build_analyzer("en_core_web_nonexistent_xx")


def test_model_absent_even_when_presidio_would_download(monkeypatch):
    import spacy.util

    monkeypatch.setattr(spacy.util, "is_package", lambda name: False)
    with pytest.raises(ModelAbsentError):
        PresidioPrivacyFilter.create(MODEL)


def test_analyzer_error_fails_closed_with_no_unfiltered_output():
    class Boom:
        def analyze(self, **kw):
            raise RuntimeError("injected analyzer error with zq.canary7731@example.org")

    boom = PresidioPrivacyFilter(Boom())
    with pytest.raises(PrivacyFilterError) as info:
        run(boom, {"a": "zq.canary7731@example.org"})
    assert "canary7731" not in str(info.value)
    with pytest.raises(PrivacyFilterError):
        boom.mask_text("anything")


def test_only_chosen_model_installed():
    import spacy.util

    installed = [
        n for n in ("en_core_web_sm", "en_core_web_md", "en_core_web_lg", "en_core_web_trf") if spacy.util.is_package(n)
    ]
    assert installed == [MODEL]


def test_api_process_imports_never_load_presidio():
    code = (
        "import sys, relayforge.entrypoints.api, relayforge.api;"
        "bad=[m for m in sys.modules if m.split('.')[0] in ('presidio_analyzer','spacy') "
        "or m.startswith('relayforge.infrastructure.privacy')];"
        "sys.exit(1 if bad else 0)"
    )
    assert subprocess.run(  # noqa: S603 - fixed argv, no untrusted input
        [sys.executable, "-c", code], check=False
    ).returncode == 0
