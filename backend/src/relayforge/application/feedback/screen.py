"""A deterministic screen for feedback text (API-080, API-082).

The API process runs no Presidio (ADR-16 keeps the privacy filter in the worker), so it cannot sanitize
free text with a model. It fails closed instead: text that carries a recognizable personal identifier or a
secret is refused and never stored. This screen is not a substitute for the privacy filter. A stored
annotation is `sanitized = false` until a reviewer accepts it (a reviewer may supply a clean text), and
only accepted feedback can become evaluation data. The result names categories and counts and never
the matched text.
"""

import re
from collections import Counter
from dataclasses import dataclass

_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("EMAIL_ADDRESS", re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}")),
    (
        "PHONE_NUMBER",
        re.compile(r"(?<![\w.])\+?\d{1,3}[\s.-]?\(?\d{2,4}\)?[\s.-]\d{3,4}[\s.-]\d{3,4}(?![\w])"),
    ),
    ("IBAN", re.compile(r"\b[A-Z]{2}\d{2}(?:[ ]?[A-Z0-9]{4}){2,7}(?:[ ]?[A-Z0-9]{1,4})?\b")),
    ("US_SSN", re.compile(r"\b\d{3}-\d{2}-\d{4}\b")),
    ("LONG_NUMBER", re.compile(r"(?<![\w.])\d{9,}(?![\w])")),
    (
        "API_KEY",
        re.compile(
            r"\b(?:sk|pk|rk)[-_][A-Za-z0-9_-]{16,}\b|\bAKIA[0-9A-Z]{16}\b|\bgh[pousr]_[A-Za-z0-9]{30,}\b"
        ),
    ),
    ("JWT", re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{5,}\b")),
    (
        "SECRET_ASSIGNMENT",
        re.compile(r"(?i)\b(?:password|passwd|secret|api[_-]?key|token|bearer)\b\s*[:=]\s*\S+"),
    ),
    ("PRIVATE_KEY", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
    ("HEX_KEY", re.compile(r"\b[A-Fa-f0-9]{32,}\b")),
)
_CARD = re.compile(r"(?<![\w.])(?:\d[ -]?){13,19}(?![\w])")


def _luhn(digits: str) -> bool:
    total = 0
    for index, char in enumerate(reversed(digits)):
        value = int(char)
        if index % 2 == 1:
            value = value * 2 - 9 if value > 4 else value * 2
        total += value
    return total % 10 == 0


@dataclass(frozen=True)
class ScreenResult:
    findings: dict[str, int]

    @property
    def blocked(self) -> bool:
        return bool(self.findings)


def screen(text: str) -> ScreenResult:
    found: Counter[str] = Counter()
    for category, pattern in _PATTERNS:
        hits = len(pattern.findall(text))
        if hits:
            found[category] += hits
    for match in _CARD.finditer(text):
        digits = re.sub(r"\D", "", match.group(0))
        if 13 <= len(digits) <= 19 and _luhn(digits):
            found["CREDIT_CARD"] += 1
    return ScreenResult(dict(sorted(found.items())))
