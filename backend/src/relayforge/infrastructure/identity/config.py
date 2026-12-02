"""Identity settings read from the environment. Missing values fail explicitly. No secret has a default."""
import os
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

SUPPORTED_ALGORITHMS = frozenset({"RS256", "RS384", "RS512", "ES256", "ES384", "PS256"})


class IdentityConfigError(RuntimeError):
    """A required identity setting is missing or unsafe."""


def _required(env: Mapping[str, str], name: str) -> str:
    value = env.get(name, "").strip()
    if not value:
        raise IdentityConfigError(f"{name} is required")
    return value


def _read_file(env: Mapping[str, str], name: str) -> bytes:
    """Bytes of the file that setting `name` points to. Errors name the setting, never the path or content."""
    try:
        return Path(_required(env, name)).read_bytes()
    except OSError as exc:
        raise IdentityConfigError(f"{name} names a file that cannot be read: {type(exc).__name__}") from None


def _seconds(env: Mapping[str, str], name: str, default: int) -> int:
    try:
        return int(env.get(name, str(default)))
    except ValueError:
        raise IdentityConfigError(f"{name} must be a whole number") from None


@dataclass(frozen=True)
class IdentitySettings:
    issuer: str
    audience: str  # the OIDC client ID of RelayForge
    jwks_uri: str  # fetched by the API directly, never by the browser
    authorization_endpoint: str  # browser-facing, reached through the reverse proxy
    token_endpoint: str  # server-to-server
    redirect_uri: str
    client_secret: str
    signing_key: bytes  # HMAC key for the short-lived login-state cookie
    allowed_origins: frozenset[str]
    algorithms: tuple[str, ...] = ("RS256",)
    session_idle_seconds: int = 1800
    session_absolute_seconds: int = 28800
    leeway_seconds: int = 30

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> "IdentitySettings":
        env = os.environ if env is None else env
        algorithms = tuple(a.strip() for a in env.get("RF_OIDC_ALGORITHMS", "RS256").split(",") if a.strip())
        bad = [a for a in algorithms if a not in SUPPORTED_ALGORITHMS]
        if not algorithms or bad:
            raise IdentityConfigError("RF_OIDC_ALGORITHMS must list asymmetric algorithms only")
        origins = frozenset(o.strip().rstrip("/") for o in _required(env, "RF_ALLOWED_ORIGINS").split(","))
        signing = _read_file(env, "RF_SESSION_SIGNING_KEY_FILE").strip()
        secret = _read_file(env, "RF_OIDC_CLIENT_SECRET_FILE").decode("utf-8", errors="replace").strip()
        if len(signing) < 32 or not secret:
            raise IdentityConfigError("signing key under 32 bytes or empty client secret")
        return cls(
            issuer=_required(env, "RF_OIDC_ISSUER"),
            audience=_required(env, "RF_OIDC_CLIENT_ID"),
            jwks_uri=_required(env, "RF_OIDC_JWKS_URI"),
            authorization_endpoint=_required(env, "RF_OIDC_AUTHORIZATION_ENDPOINT"),
            token_endpoint=_required(env, "RF_OIDC_TOKEN_ENDPOINT"),
            redirect_uri=_required(env, "RF_OIDC_REDIRECT_URI"),
            client_secret=secret,
            signing_key=signing,
            allowed_origins=origins,
            algorithms=algorithms,
            session_idle_seconds=_seconds(env, "RF_SESSION_IDLE_SECONDS", 1800),
            session_absolute_seconds=_seconds(env, "RF_SESSION_ABSOLUTE_SECONDS", 28800),
        )
