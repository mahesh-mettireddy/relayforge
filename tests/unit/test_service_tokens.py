import json
import pathlib

import pytest

from relayforge.infrastructure.service_tokens import issue_service_token

VECTORS = pathlib.Path(__file__).resolve().parents[1] / "fixtures" / "service_token_vectors.json"
SECRET = b"vector-secret-for-tests-only-0123456789abcdef"


def vector_token() -> str:
    return issue_service_token(
        SECRET,
        subject="worker-1",
        issuer="relayforge-worker",
        jti="vector-jti-0001",
        issued_at=1_800_000_000,
    )


def test_issuer_matches_the_committed_cross_language_vector() -> None:
    data = json.loads(VECTORS.read_text(encoding="utf-8"))
    assert data["token"] == vector_token(), "regenerate the fixture only with a reviewed change to the token format"


@pytest.mark.parametrize("lifetime", [0, -1, 61, 3600])
def test_lifetime_is_capped_at_60_seconds(lifetime: int) -> None:
    with pytest.raises(ValueError):
        issue_service_token(
            SECRET, subject="w", issuer="i", jti="12345678", issued_at=1, lifetime_seconds=lifetime
        )


def test_weak_secret_and_bad_ids_are_refused() -> None:
    with pytest.raises(ValueError):
        issue_service_token(b"short", subject="w", issuer="i", jti="12345678", issued_at=1)
    with pytest.raises(ValueError):
        issue_service_token(SECRET, subject="w w", issuer="i", jti="12345678", issued_at=1)
    with pytest.raises(ValueError):
        issue_service_token(SECRET, subject="w", issuer="i", jti="short", issued_at=1)
