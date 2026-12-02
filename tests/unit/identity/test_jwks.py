"""ID-token validation (SEC-01, SEC-90): issuer, audience, expiry, signature, algorithm allowlist, nonce, rotation."""
import time

import jwt
import pytest
from identity_keys import AUDIENCE, ISSUER, KeySet, StaticSource

from relayforge.infrastructure.identity.errors import AuthExpired, AuthInvalid
from relayforge.infrastructure.identity.jwks import JwksTokenVerifier


@pytest.fixture(scope="module")
def key() -> KeySet:
    return KeySet("k1")


def verifier(source: StaticSource, **kw) -> JwksTokenVerifier:  # type: ignore[no-untyped-def]
    return JwksTokenVerifier(issuer=ISSUER, audience=AUDIENCE, source=source, **kw)


def test_valid_token(key: KeySet) -> None:
    claims = verifier(StaticSource(key)).verify(key.token(), expected_nonce="n-1")
    assert (claims.issuer, claims.subject) == (ISSUER, "user-1")


@pytest.mark.parametrize("override", [{"iss": "https://evil.test"}, {"aud": "someone-else"}, {"sub": None},
                                       {"exp": None}, {"iat": None}])
def test_claim_failures(key: KeySet, override: dict) -> None:  # type: ignore[type-arg]
    with pytest.raises(AuthInvalid):
        verifier(StaticSource(key)).verify(key.token(**override))


def test_expired(key: KeySet) -> None:
    with pytest.raises(AuthExpired):
        verifier(StaticSource(key), leeway_seconds=0).verify(key.token(exp=int(time.time()) - 5))


def test_wrong_signature(key: KeySet) -> None:
    other = KeySet("k1")  # same kid, different key material
    with pytest.raises(AuthInvalid):
        verifier(StaticSource(key)).verify(other.token())


def test_unknown_kid(key: KeySet) -> None:
    with pytest.raises(AuthInvalid):
        verifier(StaticSource(key)).verify(KeySet("unknown").token())


def test_alg_none_and_hs256_confusion_rejected(key: KeySet) -> None:
    v = verifier(StaticSource(key))
    unsigned = jwt.encode({"iss": ISSUER, "aud": AUDIENCE, "sub": "x", "exp": int(time.time()) + 60},
                          None, algorithm="none", headers={"kid": "k1"})
    with pytest.raises(AuthInvalid):
        v.verify(unsigned)
    hs = jwt.encode({"iss": ISSUER, "aud": AUDIENCE, "sub": "x", "iat": 1, "exp": int(time.time()) + 60},
                    "a" * 40, algorithm="HS256", headers={"kid": "k1"})
    with pytest.raises(AuthInvalid):
        v.verify(hs)


def test_symmetric_algorithms_cannot_be_allowed(key: KeySet) -> None:
    with pytest.raises(ValueError):
        verifier(StaticSource(key), algorithms=("HS256",))


def test_nonce_mismatch(key: KeySet) -> None:
    with pytest.raises(AuthInvalid):
        verifier(StaticSource(key)).verify(key.token(), expected_nonce="different")


def test_rotation_refetch_is_rate_limited(key: KeySet) -> None:
    new = KeySet("k2")
    source = StaticSource(key)
    now = [1000.0]
    v = verifier(source, clock=lambda: now[0], refresh_interval=30)
    v.verify(key.token())
    assert source.fetches == 1
    source.keysets = [key, new]
    with pytest.raises(AuthInvalid):  # inside the interval: no refetch, so the rotated key is not known yet
        v.verify(new.token())
    assert source.fetches == 1
    now[0] += 31
    v.verify(new.token())  # after the interval the unknown kid triggers one refetch and succeeds
    assert source.fetches == 2
    for _ in range(3):  # a flood of unknown kids cannot cause more than one fetch per interval
        with pytest.raises(AuthInvalid):
            v.verify(KeySet("junk").token())
    assert source.fetches == 2
