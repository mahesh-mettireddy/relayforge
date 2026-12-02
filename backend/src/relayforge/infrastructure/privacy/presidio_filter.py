"""Presidio based implementation of PrivacyFilter (PORT-07, SEC-34, SEC-35).

Design, from the SPK-04 findings:
- The spaCy model must be installed at build time. A missing model fails startup (ADR-18).
- Presidio's email recognizer validates the TLD and misses `.test` and `.internal`. It is replaced by a
  pattern without TLD validation.
- Presidio's URL and SSN recognizers mislabel or miss values. They are replaced by explicit patterns.
- DATE_TIME and similar low-value entities are not requested. They over-flag prose and fire on digit runs.
- Overlapping findings are merged into one span before masking, so a mislabelled or partially overlapping
  finding never leaves a fragment of the value behind.
- Any analysis error raises PrivacyFilterError. The caller never receives unfiltered text.
- Only strings are scanned. Numbers (including exact decimals) and booleans pass through unchanged.
  Bytes and other unknown types are rejected (SEC-34). A mapping key containing PII blocks the payload.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal
from importlib import metadata
from typing import Any, Protocol

from relayforge.application.ports.types import FilterRequest, FilterResult
from relayforge.domain.ids import TenantContext
from relayforge.infrastructure.privacy.errors import ModelAbsentError, PrivacyFilterError

DEFAULT_MODEL = "en_core_web_sm"
DEFAULT_THRESHOLD = 0.35
MAX_DEPTH = 32
MAX_STRING_CHARS = 200_000

ENTITIES = (
    "PERSON",
    "EMAIL_ADDRESS",
    "PHONE_NUMBER",
    "CREDIT_CARD",
    "IBAN_CODE",
    "US_SSN",
    "IP_ADDRESS",
    "URL",
    "US_BANK_NUMBER",
    "US_PASSPORT",
    "US_DRIVER_LICENSE",
    "US_ITIN",
    "UK_NHS",
    "MEDICAL_LICENSE",
    "CRYPTO",
)

_LABEL = "[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?"
# No TLD validation: `.test`, `.internal`, `.local` and single-label hosts are all addresses.
EMAIL_PATTERN = rf"[A-Za-z0-9._%+\-]{{1,64}}@{_LABEL}(?:\.{_LABEL}){{0,10}}"
URL_PATTERN = r"(?i)\b(?:https?|ftp)://[^\s<>\"'`]{1,2000}|\bwww\.[^\s<>\"'`]{1,2000}"
SSN_PATTERN = r"\b\d{3}[- .]\d{2}[- .]\d{4}\b"

_REPLACED_RECOGNIZERS = ("EmailRecognizer", "UrlRecognizer", "UsSsnRecognizer")


class _Analyzer(Protocol):
    def analyze(self, *, text: str, language: str, **kwargs: Any) -> Sequence[Any]: ...


@dataclass(frozen=True)
class _Span:
    start: int
    end: int
    entity_type: str
    score: float


class _DropBelowWarning(logging.Filter):
    """Presidio's context enhancer logs the surrounding words of the analyzed text at DEBUG. A filter on
    the logger, not only its level, keeps those records out of every handler (SEC-40)."""

    def filter(self, record: logging.LogRecord) -> bool:
        return record.levelno >= logging.WARNING


def _silence_presidio_debug_logs() -> None:
    logger = logging.getLogger("presidio-analyzer")
    logger.setLevel(logging.WARNING)
    if not any(isinstance(f, _DropBelowWarning) for f in logger.filters):
        logger.addFilter(_DropBelowWarning())


def require_model(model_name: str) -> None:
    """Fail closed when the model package is missing. Runs before Presidio loads, because Presidio's
    spaCy engine would otherwise try to download the model."""
    try:
        import spacy.util
    except Exception as exc:
        raise PrivacyFilterError(f"spaCy unavailable: {type(exc).__name__}") from exc
    if not spacy.util.is_package(model_name):
        raise ModelAbsentError(f"spaCy model {model_name!r} is not installed (no runtime download)")


def build_analyzer(model_name: str = DEFAULT_MODEL) -> Any:
    """Build the analyzer with the project's recognizers. Raises PrivacyFilterError on any failure."""
    require_model(model_name)
    _silence_presidio_debug_logs()
    try:
        from presidio_analyzer import AnalyzerEngine, Pattern, PatternRecognizer
        from presidio_analyzer.nlp_engine import NlpEngineProvider

        nlp = NlpEngineProvider(
            nlp_configuration={
                "nlp_engine_name": "spacy",
                "models": [{"lang_code": "en", "model_name": model_name}],
            }
        ).create_engine()
        analyzer = AnalyzerEngine(nlp_engine=nlp, supported_languages=["en"])
        for name in _REPLACED_RECOGNIZERS:
            analyzer.registry.remove_recognizer(name)
        for entity, rule, regex, score in (
            ("EMAIL_ADDRESS", "RF-EMAIL", EMAIL_PATTERN, 0.95),
            ("URL", "RF-URL", URL_PATTERN, 0.9),
            ("US_SSN", "RF-SSN", SSN_PATTERN, 0.85),
        ):
            analyzer.registry.add_recognizer(
                PatternRecognizer(
                    supported_entity=entity,
                    name=f"{rule}-recognizer",
                    patterns=[Pattern(rule, regex, score)],
                    supported_language="en",
                )
            )
        return analyzer
    except PrivacyFilterError:
        raise
    except Exception as exc:
        raise PrivacyFilterError(f"analyzer failed to start: {type(exc).__name__}") from exc


def _merge(spans: Sequence[_Span]) -> list[_Span]:
    """Union of overlapping or touching spans. The label comes from the highest score, then the longest."""
    merged: list[list[Any]] = []  # [start, end, best_span]
    for s in sorted(spans, key=lambda x: (x.start, -x.end)):
        if merged and s.start <= merged[-1][1]:
            cur = merged[-1]
            cur[1] = max(cur[1], s.end)
            best: _Span = cur[2]
            if (s.score, s.end - s.start) > (best.score, best.end - best.start):
                cur[2] = s
        else:
            merged.append([s.start, s.end, s])
    return [_Span(m[0], m[1], m[2].entity_type, m[2].score) for m in merged]


class PresidioPrivacyFilter:
    """PORT-07 implementation. Construct with `PresidioPrivacyFilter.create()` in the worker process."""

    def __init__(self, analyzer: _Analyzer, *, model_name: str = DEFAULT_MODEL,
                 score_threshold: float = DEFAULT_THRESHOLD) -> None:
        self._analyzer = analyzer
        self._model_name = model_name
        self._threshold = score_threshold

    @classmethod
    def create(
        cls, model_name: str = DEFAULT_MODEL, score_threshold: float = DEFAULT_THRESHOLD
    ) -> PresidioPrivacyFilter:
        return cls(build_analyzer(model_name), model_name=model_name, score_threshold=score_threshold)

    @property
    def config_fingerprint(self) -> str:
        """Hash of recognizer configuration, model and package versions, for reports (SECURITY 9.3 step 5)."""
        versions = {}
        for pkg in ("presidio-analyzer", "spacy", self._model_name.replace("_", "-")):
            try:
                versions[pkg] = metadata.version(pkg)
            except metadata.PackageNotFoundError:
                versions[pkg] = "unknown"
        cfg = {
            "entities": ENTITIES,
            "threshold": self._threshold,
            "patterns": [EMAIL_PATTERN, URL_PATTERN, SSN_PATTERN],
            "versions": versions,
        }
        return hashlib.sha256(json.dumps(cfg, sort_keys=True).encode()).hexdigest()

    def mask_text(self, text: str, counters: Counter[str] | None = None) -> str:
        """Mask one string. Raises PrivacyFilterError on any analyzer failure."""
        if len(text) > MAX_STRING_CHARS:
            raise PrivacyFilterError("string exceeds the filter size limit")
        if not text:
            return text
        try:
            results = self._analyzer.analyze(
                text=text, language="en", entities=list(ENTITIES), score_threshold=self._threshold
            )
            spans = [_Span(int(r.start), int(r.end), str(r.entity_type), float(r.score)) for r in results]
        except Exception as exc:
            raise PrivacyFilterError(f"analysis failed: {type(exc).__name__}") from exc
        out: list[str] = []
        pos = 0
        for span in _merge(spans):
            out.append(text[pos : span.start])
            out.append(f"<{span.entity_type}>")
            pos = span.end
            if counters is not None:
                counters[span.entity_type] += 1
        out.append(text[pos:])
        return "".join(out)

    def _walk(self, value: Any, counters: Counter[str], depth: int) -> Any:
        if depth > MAX_DEPTH:
            raise _Blocked("depth_exceeded")
        if value is None or isinstance(value, bool | int | float | Decimal):
            return value
        if isinstance(value, str):
            return self.mask_text(value, counters)
        if isinstance(value, Mapping):
            result: dict[str, Any] = {}
            for key, item in value.items():
                if not isinstance(key, str):
                    raise _Blocked("non_string_key")
                if self.mask_text(key) != key:
                    raise _Blocked("sensitive_key")
                result[key] = self._walk(item, counters, depth + 1)
            return result
        if isinstance(value, list | tuple):
            return [self._walk(item, counters, depth + 1) for item in value]
        raise _Blocked("unsupported_type")

    def _filter_sync(self, request: FilterRequest) -> FilterResult:
        if request.direction not in ("INPUT", "OUTPUT"):
            raise PrivacyFilterError("unknown direction")
        counters: Counter[str] = Counter()
        try:
            sanitized = self._walk(request.payload, counters, 0)
        except _Blocked as blocked:
            return FilterResult(allowed=False, sanitized=None, counters={f"blocked.{blocked.reason}": 1})
        return FilterResult(allowed=True, sanitized=sanitized, counters=dict(counters))

    async def filter(self, ctx: TenantContext, request: FilterRequest) -> FilterResult:
        # Presidio is CPU bound and synchronous. Run it off the event loop.
        return await asyncio.to_thread(self._filter_sync, request)


class _Blocked(Exception):
    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason
