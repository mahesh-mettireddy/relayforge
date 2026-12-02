"""Real RSA key material generated per test session. Nothing here is a credential of any system."""
import json
import time
from typing import Any

import jwt
from cryptography.hazmat.primitives.asymmetric import rsa
from jwt.algorithms import RSAAlgorithm

ISSUER = "https://idp.test/dex"
AUDIENCE = "relayforge-test"


class KeySet:
    def __init__(self, kid: str) -> None:
        self.kid = kid
        self.private = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        jwk = json.loads(RSAAlgorithm.to_jwk(self.private.public_key()))
        jwk.update({"kid": kid, "use": "sig", "alg": "RS256"})
        self.jwk = jwk

    def token(self, *, alg: str = "RS256", **overrides: Any) -> str:
        now = int(time.time())
        claims: dict[str, Any] = {
            "iss": ISSUER, "aud": AUDIENCE, "sub": "user-1", "iat": now, "exp": now + 300, "nonce": "n-1",
        }
        claims.update({k: v for k, v in overrides.items() if v is not None})
        for k, v in overrides.items():
            if v is None:
                claims.pop(k, None)
        return jwt.encode(claims, self.private, algorithm=alg, headers={"kid": self.kid})


class StaticSource:
    def __init__(self, *keysets: KeySet) -> None:
        self.keysets = list(keysets)
        self.fetches = 0

    def fetch(self) -> dict[str, Any]:
        self.fetches += 1
        return {"keys": [k.jwk for k in self.keysets]}
