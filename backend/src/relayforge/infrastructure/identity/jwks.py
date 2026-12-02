"""ID-token verification through JWKS: issuer, audience, expiry, signature, algorithm allowlist (SEC-01)."""
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Protocol

import httpx
import jwt
from jwt import PyJWK

from relayforge.infrastructure.identity.errors import AuthExpired, AuthInvalid


class JwksSource(Protocol):
    def fetch(self) -> Mapping[str, Any]: ...


class HttpJwksSource:
    """Fetches the key set over HTTP with a short timeout. Redirects are not followed."""

    def __init__(self, uri: str, timeout: float = 5.0) -> None:
        self._uri = uri
        self._timeout = timeout

    def fetch(self) -> Mapping[str, Any]:
        response = httpx.get(self._uri, timeout=self._timeout, follow_redirects=False)
        response.raise_for_status()
        body = response.json()
        if not isinstance(body, dict) or not isinstance(body.get("keys"), list):
            raise AuthInvalid("The identity provider key set is malformed.")
        return body


@dataclass(frozen=True)
class VerifiedClaims:
    issuer: str
    subject: str
    expires_at: int
    nonce: str | None
    raw: Mapping[str, Any]


class JwksTokenVerifier:
    """Verifies ID tokens. An unknown `kid` refetches the key set, at most once per `refresh_interval`."""

    def __init__(
        self,
        *,
        issuer: str,
        audience: str,
        source: JwksSource,
        algorithms: Sequence[str] = ("RS256",),
        leeway_seconds: int = 30,
        refresh_interval: float = 30.0,
        clock: Callable[[], float] = time.time,
    ) -> None:
        if not algorithms or any(a.upper().startswith(("HS", "NONE")) for a in algorithms):
            raise ValueError("only asymmetric algorithms may be allowed")
        self._issuer = issuer
        self._audience = audience
        self._source = source
        self._algorithms = list(algorithms)
        self._leeway = leeway_seconds
        self._refresh_interval = refresh_interval
        self._clock = clock
        self._keys: dict[str, PyJWK] = {}
        self._last_fetch = float("-inf")
        self._lock = threading.Lock()

    def _refresh(self) -> None:
        now = self._clock()
        if now - self._last_fetch < self._refresh_interval:
            return
        self._last_fetch = now
        try:
            document = self._source.fetch()
        except (httpx.HTTPError, ValueError) as exc:
            raise AuthInvalid("The identity provider key set is unavailable.") from exc
        keys: dict[str, PyJWK] = {}
        for entry in document.get("keys", []):
            kid = entry.get("kid")
            if isinstance(kid, str) and entry.get("use", "sig") == "sig":
                try:
                    keys[kid] = PyJWK(entry)
                except jwt.PyJWTError:
                    continue
        self._keys = keys

    def _key_for(self, kid: str) -> PyJWK:
        with self._lock:
            if kid not in self._keys:
                self._refresh()
            key = self._keys.get(kid)
        if key is None:
            raise AuthInvalid("The token was signed with an unknown key.")
        return key

    def verify(self, token: str, *, expected_nonce: str | None = None) -> VerifiedClaims:
        try:
            header = jwt.get_unverified_header(token)
        except jwt.PyJWTError as exc:
            raise AuthInvalid("The token is malformed.") from exc
        alg, kid = header.get("alg"), header.get("kid")
        if alg not in self._algorithms or not isinstance(kid, str):
            raise AuthInvalid("The token algorithm or key ID is not accepted.")
        key = self._key_for(kid)
        try:
            claims = jwt.decode(
                token,
                key.key,
                algorithms=self._algorithms,
                audience=self._audience,
                issuer=self._issuer,
                leeway=self._leeway,
                options={"require": ["exp", "iat", "iss", "aud", "sub"]},
            )
        except jwt.ExpiredSignatureError as exc:
            raise AuthExpired() from exc
        except jwt.PyJWTError as exc:
            raise AuthInvalid("The token failed verification.") from exc
        subject = claims["sub"]
        if not isinstance(subject, str) or not subject:
            raise AuthInvalid("The token subject is invalid.")
        if expected_nonce is not None and claims.get("nonce") != expected_nonce:
            raise AuthInvalid("The token nonce does not match.")
        nonce = claims.get("nonce")
        return VerifiedClaims(
            issuer=claims["iss"], subject=subject, expires_at=int(claims["exp"]),
            nonce=nonce if isinstance(nonce, str) else None, raw=claims,
        )
