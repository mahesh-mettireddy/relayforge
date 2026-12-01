"""Redact secrets from text artifacts in place before upload. Binary files are left untouched.

Defence in depth only. Artifacts must already contain synthetic data. The patterns are
deliberately broad and over-redact rather than under-redact.
"""
import pathlib
import re
import sys

PATTERNS = [
    re.compile(r"(?i)(authorization:\s*bearer\s+)[A-Za-z0-9._~+/=-]+"),
    re.compile(r"(?i)(cookie:\s*)[^\r\n]+"),
    re.compile(r"(?i)\b(api[_-]?key|secret|token|password|passwd)\b(\s*[=:]\s*)[^\s\"',;]+"),
    re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{5,}\b"),
    re.compile(r"\bsk-[A-Za-z0-9_-]{16,}\b"),
    re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}\b"),
]
TEXT_SUFFIXES = {".log", ".txt", ".json", ".xml", ".html", ".md", ".yml", ".yaml", ".csv"}


def redact(text: str) -> str:
    text = PATTERNS[0].sub(r"\1[REDACTED]", text)
    text = PATTERNS[1].sub(r"\1[REDACTED]", text)
    text = PATTERNS[2].sub(lambda m: f"{m.group(1)}{m.group(2)}[REDACTED]", text)
    for p in PATTERNS[3:]:
        text = p.sub("[REDACTED]", text)
    return text


def main(paths: list[str]) -> int:
    count = 0
    for root in paths:
        p = pathlib.Path(root)
        files = [p] if p.is_file() else [f for f in p.rglob("*") if f.is_file()] if p.exists() else []
        for f in files:
            if f.suffix.lower() not in TEXT_SUFFIXES:
                continue
            old = f.read_text(encoding="utf-8", errors="replace")
            new = redact(old)
            if new != old:
                f.write_text(new, encoding="utf-8")
                count += 1
    print(f"redacted {count} file(s)")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
