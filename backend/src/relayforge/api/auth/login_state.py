"""Short-lived signed cookie that carries state, nonce and the PKCE verifier between login and callback."""
import base64
import hashlib
import hmac
import json
import time
from collections.abc import Callable

from relayforge.infrastructure.identity.errors import AuthInvalid

MAX_AGE_SECONDS = 600


def _mac(key: bytes, payload: bytes) -> str:
    return base64.urlsafe_b64encode(hmac.new(key, payload, hashlib.sha256).digest()).decode().rstrip("=")


def seal(key: bytes, state: str, nonce: str, verifier: str, now: Callable[[], float] = time.time) -> str:
    payload = base64.urlsafe_b64encode(
        json.dumps({"s": state, "n": nonce, "v": verifier, "t": int(now())}).encode()
    ).decode().rstrip("=")
    return f"{payload}.{_mac(key, payload.encode())}"


def unseal(key: bytes, value: str | None, now: Callable[[], float] = time.time) -> tuple[str, str, str]:
    if not value or "." not in value:
        raise AuthInvalid("The login state is missing.")
    payload, _, mac = value.partition(".")
    if not hmac.compare_digest(mac, _mac(key, payload.encode())):
        raise AuthInvalid("The login state is invalid.")
    try:
        data = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
        state, nonce, verifier, issued = data["s"], data["n"], data["v"], int(data["t"])
    except (ValueError, KeyError, TypeError) as exc:
        raise AuthInvalid("The login state is invalid.") from exc
    if now() - issued > MAX_AGE_SECONDS:
        raise AuthInvalid("The login state has expired.")
    return str(state), str(nonce), str(verifier)
