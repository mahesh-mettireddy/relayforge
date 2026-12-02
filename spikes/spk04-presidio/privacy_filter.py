"""SPK-04 spike: Presidio analyzer with an explicitly configured, build-time spaCy model.

Isolated compatibility spike, not production code (TASK-24 builds the real filter).
Decisions under test: ADR-06 (fail closed, no unfiltered fallback) and ADR-18 (model baked
at image build, never downloaded at runtime, startup fails when it is absent).
"""
from __future__ import annotations

from dataclasses import dataclass

DEFAULT_MODEL = "en_core_web_sm"


class PrivacyFilterError(RuntimeError):
    """The privacy filter cannot guarantee a result. Callers must not send the text onward."""


class ModelAbsentError(PrivacyFilterError):
    """The configured spaCy model package is not installed."""


@dataclass(frozen=True)
class Finding:
    entity_type: str
    start: int
    end: int
    score: float


def require_model(model_name: str) -> None:
    """Fail closed when the model package is missing. This runs before Presidio loads,
    because Presidio's spaCy engine would otherwise try to download the model."""
    try:
        import spacy.util
    except Exception as exc:  # spaCy itself missing or broken
        raise PrivacyFilterError(f"spaCy unavailable: {type(exc).__name__}") from exc
    if not spacy.util.is_package(model_name):
        raise ModelAbsentError(f"spaCy model {model_name!r} is not installed (no runtime download)")


def build_analyzer(model_name: str = DEFAULT_MODEL):
    require_model(model_name)
    try:
        from presidio_analyzer import AnalyzerEngine
        from presidio_analyzer.nlp_engine import NlpEngineProvider

        nlp = NlpEngineProvider(
            nlp_configuration={
                "nlp_engine_name": "spacy",
                "models": [{"lang_code": "en", "model_name": model_name}],
            }
        ).create_engine()
        return AnalyzerEngine(nlp_engine=nlp, supported_languages=["en"])
    except PrivacyFilterError:
        raise
    except Exception as exc:
        raise PrivacyFilterError(f"analyzer failed to start: {type(exc).__name__}") from exc


def detect(analyzer, text: str, score_threshold: float = 0.35) -> list[Finding]:
    """Return findings, or raise PrivacyFilterError. Never returns an empty list because of an error."""
    try:
        results = analyzer.analyze(text=text, language="en", score_threshold=score_threshold)
    except Exception as exc:
        raise PrivacyFilterError(f"analysis failed: {type(exc).__name__}") from exc
    return [Finding(r.entity_type, r.start, r.end, r.score) for r in results]


def mask(analyzer, text: str) -> str:
    """Replace each finding with <ENTITY_TYPE>. Fails closed via detect()."""
    out, pos = [], 0
    for f in sorted(detect(analyzer, text), key=lambda f: (f.start, -f.end)):
        if f.start < pos:
            continue
        out.append(text[pos : f.start])
        out.append(f"<{f.entity_type}>")
        pos = f.end
    out.append(text[pos:])
    return "".join(out)
