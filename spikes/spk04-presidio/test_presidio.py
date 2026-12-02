"""SPK-04 evidence: canary detection and fail-closed behaviour of the Presidio filter.

Expectations come from ADR-06, ADR-18 and docs/SECURITY.md 9.3, not from observed behaviour.
A missing Presidio or model is an error here, never a skip.
"""
import collections
import json
import os
import pathlib

import pytest

import privacy_filter as pf
from canaries import BENIGN, CANARIES, DETERMINISTIC, NON_PUBLIC_TLD_EMAILS

MODEL = os.environ.get("SPK04_MODEL", pf.DEFAULT_MODEL)
REPORT = pathlib.Path(os.environ.get("SPK04_REPORT", "spk04-report.json"))


@pytest.fixture(scope="module")
def analyzer():
    return pf.build_analyzer(MODEL)


def _hits(analyzer, template, value):
    text = template.format(v=value)
    start = text.index(value)
    end = start + len(value)
    return text, [f for f in pf.detect(analyzer, text) if f.start < end and f.end > start]


def test_recall_per_entity_type_and_false_positives(analyzer):
    tot, found = collections.Counter(), collections.Counter()
    leaks = []
    for etype, template, value in CANARIES:
        text, hits = _hits(analyzer, template, value)
        tot[etype] += 1
        if any(h.entity_type == etype for h in hits):
            found[etype] += 1
        masked = pf.mask(analyzer, text)
        if value in masked:
            leaks.append((etype, value))
    benign_fp = []
    for text in BENIGN:
        benign_fp += [(text, f.entity_type) for f in pf.detect(analyzer, text)]
    non_public = []
    for template, value in NON_PUBLIC_TLD_EMAILS:
        text, hits = _hits(analyzer, template, value)
        non_public.append(
            {
                "value": value,
                "detected_as_email": any(h.entity_type == "EMAIL_ADDRESS" for h in hits),
                "masked_text": pf.mask(analyzer, text),
            }
        )
    report = {
        "model": MODEL,
        "recall": {e: found[e] / tot[e] for e in tot},
        "counts": {e: [found[e], tot[e]] for e in tot},
        "masking_leaks": [e for e, _ in leaks],
        "non_public_tld_emails_reported_only": non_public,
        "benign_samples": len(BENIGN),
        "benign_false_positives": [[t, e] for t, e in benign_fp],
    }
    REPORT.write_text(json.dumps(report, indent=2))
    print(json.dumps(report, indent=2))
    for etype in DETERMINISTIC:
        assert found[etype] == tot[etype], f"{etype} recall {found[etype]}/{tot[etype]}"
    assert not [x for x in leaks if x[0] in DETERMINISTIC], "canary survived masking"


def test_model_absent_fails_closed_without_download(monkeypatch):
    import spacy.cli

    def no_download(*a, **k):
        raise AssertionError("runtime model download attempted")

    monkeypatch.setattr(spacy.cli, "download", no_download)
    with pytest.raises(pf.ModelAbsentError):
        pf.build_analyzer("en_core_web_nonexistent_xx")


def test_model_absent_even_when_presidio_would_download(monkeypatch):
    """Removing the model must fail for the right reason: the installed-package check, not network."""
    import spacy.util

    monkeypatch.setattr(spacy.util, "is_package", lambda name: False)
    with pytest.raises(pf.ModelAbsentError):
        pf.build_analyzer(MODEL)


def test_analyzer_error_fails_closed(analyzer):
    class Boom:
        def analyze(self, **kw):
            raise RuntimeError("injected analyzer error")

    with pytest.raises(pf.PrivacyFilterError):
        pf.detect(Boom(), "anything")
    with pytest.raises(pf.PrivacyFilterError):
        pf.mask(Boom(), "anything")


def test_only_chosen_model_installed():
    import spacy.util

    installed = [n for n in ("en_core_web_sm", "en_core_web_md", "en_core_web_lg", "en_core_web_trf")
                 if spacy.util.is_package(n)]
    assert installed == [MODEL]
