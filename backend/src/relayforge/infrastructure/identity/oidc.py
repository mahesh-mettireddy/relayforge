"""Authorization-code flow with PKCE against the configured OIDC provider (server side only)."""
import base64
import hashlib
import secrets
from dataclasses import dataclass
from urllib.parse import urlencode

import httpx

from relayforge.infrastructure.identity.config import IdentitySettings
from relayforge.infrastructure.identity.errors import AuthInvalid


@dataclass(frozen=True)
class LoginRequest:
    url: str
    state: str
    nonce: str
    code_verifier: str


def build_login_request(settings: IdentitySettings) -> LoginRequest:
    state, nonce, verifier = secrets.token_urlsafe(24), secrets.token_urlsafe(24), secrets.token_urlsafe(48)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    query = urlencode({
        "response_type": "code", "client_id": settings.audience, "redirect_uri": settings.redirect_uri,
        "scope": "openid", "state": state, "nonce": nonce,
        "code_challenge": challenge, "code_challenge_method": "S256",
    })
    return LoginRequest(f"{settings.authorization_endpoint}?{query}", state, nonce, verifier)


def exchange_code(settings: IdentitySettings, code: str, code_verifier: str, timeout: float = 10.0) -> str:
    """Returns the raw ID token. The access token is never kept."""
    try:
        response = httpx.post(
            settings.token_endpoint,
            data={"grant_type": "authorization_code", "code": code, "redirect_uri": settings.redirect_uri,
                  "code_verifier": code_verifier},
            auth=(settings.audience, settings.client_secret),
            timeout=timeout, follow_redirects=False,
        )
        response.raise_for_status()
        token = response.json().get("id_token")
    except (httpx.HTTPError, ValueError) as exc:
        raise AuthInvalid("The authorization code could not be exchanged.") from exc
    if not isinstance(token, str) or not token:
        raise AuthInvalid("The provider returned no ID token.")
    return token
