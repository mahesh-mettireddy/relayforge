"""Redact secrets from text artifacts in place before upload. Binary files are left untouched.

Defence in depth only. Artifacts must already contain synthetic data. The patterns are
deliberately broad and over-redact rather than under-redact.
"""
import argparse
import os
import pathlib
import re
import sys
from xml.etree import ElementTree as ET

PATTERNS = [
    re.compile(r"(?i)(authorization:\s*bearer\s+)[A-Za-z0-9._~+/=-]+"),
    re.compile(r"(?i)(cookie:\s*)[^\r\n]+"),
    re.compile(r"(?i)\b(api[_-]?key|secret|token|password|passwd)\b(\s*[=:]\s*)[^\s\"',;]+"),
    re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{5,}\b"),
    re.compile(r"\bsk-[A-Za-z0-9_-]{16,}\b"),
    re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}\b"),
]
TEXT_SUFFIXES = {".log", ".txt", ".json", ".xml", ".html", ".md", ".yml", ".yaml", ".csv"}
EXTRA_PATTERNS = (
    (re.compile(r"(?i)\b([a-z][a-z0-9+.-]*://)[^/\s:@]+:[^/\s@]+@"), r"\1[REDACTED]@"),
    (re.compile(r"(?i)\b(PGPASSWORD\s*=\s*)\S+"), r"\1[REDACTED]"),
    (re.compile(r"(?i)\b(PASSWORD\s+)'(?:[^']|'')*'"), r"\1'[REDACTED]'"),
    (re.compile(r"(?i)(-pass(?:in|out)?\s+(?:pass|env|file|fd):)\S+"), r"\1[REDACTED]"),
    (re.compile(r"(?m)^([^\s:#]+:\d+|\*):([^\s:]+|\*):([^\s:]+):\S+$"), r"\1:\2:\3:[REDACTED]"),
    (
        re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?(?:-----END [A-Z ]*PRIVATE KEY-----|\Z)", re.S),
        "[REDACTED]",
    ),
)


def redact(text: str, secrets: tuple[str, ...] = ()) -> str:
    for secret in secrets:
        if secret:
            text = text.replace(secret, "[REDACTED]")
    text = PATTERNS[0].sub(r"\1[REDACTED]", text)
    text = PATTERNS[1].sub(r"\1[REDACTED]", text)
    text = PATTERNS[2].sub(lambda m: f"{m.group(1)}{m.group(2)}[REDACTED]", text)
    for p in PATTERNS[3:]:
        text = p.sub("[REDACTED]", text)
    for pattern, replacement in EXTRA_PATTERNS:
        text = pattern.sub(replacement, text)
    return text


def redact_xml(text: str, secrets: tuple[str, ...] = ()) -> str:
    """Keep the report structure intact when a log message has no final newline."""
    if "<!DOCTYPE" in text:
        raise ValueError("XML document types are not supported in CI evidence")
    root = ET.fromstring(text)  # noqa: S314  (CI-produced XML without document types)
    for element in root.iter():
        for key, value in element.attrib.items():
            element.set(key, redact(value, secrets))
        if element.text is not None:
            element.text = redact(element.text, secrets)
        if element.tail is not None:
            element.tail = redact(element.tail, secrets)
    return ET.tostring(root, encoding="unicode")


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--scrub-env", action="append", default=[])
    parser.add_argument("paths", nargs="*")
    args = parser.parse_args(argv)
    secrets = tuple(os.environ.get(var, "") for var in args.scrub_env)
    count = 0
    for root in args.paths:
        p = pathlib.Path(root)
        files = [p] if p.is_file() else [f for f in p.rglob("*") if f.is_file()] if p.exists() else []
        for f in files:
            if f.suffix.lower() not in TEXT_SUFFIXES:
                continue
            old = f.read_text(encoding="utf-8", errors="replace")
            new = redact_xml(old, secrets) if f.suffix.lower() == ".xml" else redact(old, secrets)
            if new != old:
                f.write_text(new, encoding="utf-8")
                count += 1
    print(f"redacted {count} file(s)")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
