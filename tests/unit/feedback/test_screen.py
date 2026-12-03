"""The deterministic feedback screen (API-080): what it refuses, what it lets through, and that it never echoes."""

import pytest

from relayforge.application.feedback.screen import screen

# Built at run time from pieces so that no complete secret-shaped literal is stored in the repository.
CLOUD_KEY_ID = "AK" + "IA" + "ABCDEFGHIJKLMNOP"
JWT_LIKE = ".".join(("eyJ" + "hbGciOiJIUzI1NiJ9", "eyJ" + "zdWIiOiIxMjM0NTY3ODkwIn0", "abcdefghijk"))


@pytest.mark.parametrize(
    ("text", "category"),
    [
        ("contact jane.doe+ledger@example.com about it", "EMAIL_ADDRESS"),
        ("call +44 20 7946 0958 tomorrow", "PHONE_NUMBER"),
        ("call 415-555-0132 tomorrow", "PHONE_NUMBER"),
        ("paid with 4111 1111 1111 1111", "CREDIT_CARD"),
        ("paid with 4111-1111-1111-1111", "CREDIT_CARD"),
        ("account DE89 3704 0044 0532 0130 00 was debited", "IBAN"),
        ("ssn 123-45-6789 on file", "US_SSN"),
        ("customer id 1234567890123", "LONG_NUMBER"),
        ("key sk-live-abcdefghijklmnop1234 leaked", "API_KEY"),
        (f"{CLOUD_KEY_ID} is the id", "API_KEY"),
        (f"token {JWT_LIKE}", "JWT"),
        ("password = hunter2 was in the log", "SECRET_ASSIGNMENT"),
        ("api_key: abc123", "SECRET_ASSIGNMENT"),
        ("-----BEGIN RSA PRIVATE KEY----- MIIB", "PRIVATE_KEY"),
        ("hash da39a3ee5e6b4b0d3255bfef95601890afd80709 shown", "HEX_KEY"),
    ],
)
def test_identifiers_and_secrets_are_refused(text: str, category: str) -> None:
    result = screen(text)
    assert result.blocked and category in result.findings
    assert all(isinstance(count, int) for count in result.findings.values())  # categories and counts, never text


@pytest.mark.parametrize(
    "text",
    [
        "The plan matched 41 of 43 rows but skipped the two rounding cases.",
        "Total 50000.00 expected, 49,999.50 found, difference 0.50 EUR.",
        "Step 3 chose orders.update where orders.read was enough.",
        "Run 3f2b8c1e-5d4a-4b7e-9a10-2c6d8e0f1a23 failed at the verify step.",
        "The invoice number INV-2025-0042 was posted twice.",
        "Release 2025.01.15 posted 12 entries in 3 batches.",
    ],
)
def test_ordinary_feedback_passes(text: str) -> None:
    assert not screen(text).blocked


def test_findings_are_counted_and_sorted() -> None:
    result = screen("a@b.example and c@d.example, token: xyz")
    assert result.findings == {"EMAIL_ADDRESS": 2, "SECRET_ASSIGNMENT": 1}
    assert list(result.findings) == sorted(result.findings)


def test_a_number_that_only_looks_like_a_card_is_still_refused_as_a_phone_number() -> None:
    assert screen("4111 1111 1111 1112").findings == {"PHONE_NUMBER": 1}  # fail closed
