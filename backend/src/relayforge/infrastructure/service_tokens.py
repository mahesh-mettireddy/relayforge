"""Worker-side issuance of the short-lived service token for the Pi gateway (SEC-91, API-G-01).

HS256 over a per-deployment secret. Audience `pi-gateway`, lifetime at most 60 seconds, one operation
claim, a unique token ID. The gateway verifies the same fields in `reasoning-worker/src/auth.ts`.
Only the worker process may hold the secret. The API process never imports this module (SEC-96).
"""
import base64
import hashlib
import hmac
import json
import re

AUDIENCE = "pi-gateway"
OPERATION = "proposals:generate"
MAX_LIFETIME_SECONDS = 60
_ID = re.compile(r"^[A-Za-z0-9_.:-]{1,128}$")


def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _json(obj: dict[str, object]) -> bytes:
    return json.dumps(obj, separators=(",", ":"), sort_keys=True).encode("utf-8")


def issue_service_token(
    secret: bytes,
    *,
    subject: str,
    issuer: str,
    jti: str,
    issued_at: int,
    lifetime_seconds: int = MAX_LIFETIME_SECONDS,
    kid: str | None = None,
    operation: str = OPERATION,
) -> str:
    if len(secret) < 32:
        raise ValueError("signing secret is too short")
    if not 1 <= lifetime_seconds <= MAX_LIFETIME_SECONDS:
        raise ValueError("token lifetime must be between 1 and 60 seconds")
    if not (_ID.match(subject) and _ID.match(issuer) and 8 <= len(jti) <= 128):
        raise ValueError("invalid subject, issuer or token id")
    header: dict[str, object] = {"alg": "HS256", "typ": "JWT"}
    if kid is not None:
        header["kid"] = kid
    claims: dict[str, object] = {
        "aud": AUDIENCE,
        "iss": issuer,
        "sub": subject,
        "jti": jti,
        "iat": issued_at,
        "exp": issued_at + lifetime_seconds,
        "op": operation,
    }
    signing_input = f"{_b64(_json(header))}.{_b64(_json(claims))}"
    sig = hmac.new(secret, signing_input.encode("ascii"), hashlib.sha256).digest()
    return f"{signing_input}.{_b64(sig)}"
