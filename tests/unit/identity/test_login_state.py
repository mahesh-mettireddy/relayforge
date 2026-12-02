import pytest

from relayforge.api.auth import login_state
from relayforge.infrastructure.identity.errors import AuthInvalid

KEY = b"k" * 32


def test_roundtrip_and_tamper() -> None:
    sealed = login_state.seal(KEY, "s", "n", "v")
    assert login_state.unseal(KEY, sealed) == ("s", "n", "v")
    with pytest.raises(AuthInvalid):
        login_state.unseal(b"x" * 32, sealed)
    with pytest.raises(AuthInvalid):
        login_state.unseal(KEY, sealed[:-2] + "AA")
    with pytest.raises(AuthInvalid):
        login_state.unseal(KEY, None)


def test_expiry() -> None:
    sealed = login_state.seal(KEY, "s", "n", "v", now=lambda: 1000.0)
    with pytest.raises(AuthInvalid):
        login_state.unseal(KEY, sealed, now=lambda: 1000.0 + login_state.MAX_AGE_SECONDS + 1)
