import pytest

from relayforge.infrastructure.identity.config import IdentityConfigError, IdentitySettings


def base(tmp_path):  # type: ignore[no-untyped-def]
    (tmp_path / "sign").write_bytes(b"s" * 40)
    (tmp_path / "cs").write_text("client-value\n")
    return {
        "RF_OIDC_ISSUER": "https://idp.test/dex", "RF_OIDC_CLIENT_ID": "c", "RF_OIDC_JWKS_URI": "http://dex/keys",
        "RF_OIDC_AUTHORIZATION_ENDPOINT": "https://idp.test/dex/auth", "RF_OIDC_TOKEN_ENDPOINT": "http://dex/token",
        "RF_OIDC_REDIRECT_URI": "https://app.test/auth/callback", "RF_ALLOWED_ORIGINS": "https://app.test",
        "RF_SESSION_SIGNING_KEY_FILE": str(tmp_path / "sign"), "RF_OIDC_CLIENT_SECRET_FILE": str(tmp_path / "cs"),
    }


def test_loads(tmp_path) -> None:  # type: ignore[no-untyped-def]
    s = IdentitySettings.from_env(base(tmp_path))
    assert s.algorithms == ("RS256",) and s.allowed_origins == {"https://app.test"}


def test_missing_value_fails_explicitly(tmp_path) -> None:  # type: ignore[no-untyped-def]
    env = base(tmp_path)
    del env["RF_OIDC_ISSUER"]
    with pytest.raises(IdentityConfigError):
        IdentitySettings.from_env(env)


def test_symmetric_algorithm_refused(tmp_path) -> None:  # type: ignore[no-untyped-def]
    env = base(tmp_path) | {"RF_OIDC_ALGORITHMS": "HS256"}
    with pytest.raises(IdentityConfigError):
        IdentitySettings.from_env(env)
