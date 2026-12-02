"""Add one throwaway Dex test identity with a random password to the CI Dex config.

Takes the config rendered by make_ci_secrets.sh and switches it to the password database with a single static
user (the approved deploy/dex/config.yaml.example shape: enablePasswordDB true, staticPasswords). The mock
connector is removed so the login page shows the password form directly. The password is generated here, masked
for the log, and handed to later steps only through GITHUB_ENV. It is never printed and never written to a
file that is uploaded. The bcrypt hash is computed in process (the `crypt` module, glibc bcrypt) so the
password never appears in an argument list.
"""
import argparse
import os
import re
import secrets
import sys
import uuid

EMAIL = "ci-user@example.test"


def bcrypt_hash(password: str) -> str:
    try:
        import bcrypt  # type: ignore[import-not-found]

        return bcrypt.hashpw(password.encode(), bcrypt.gensalt(10)).decode()
    except ImportError:
        import crypt  # removed in Python 3.13; the CI runners use 3.12

        h = crypt.crypt(password, crypt.mksalt(crypt.METHOD_BLOWFISH, rounds=1 << 10))
        if not h or not h.startswith("$2"):
            raise SystemExit("no bcrypt implementation available") from None
        return h


def render(config: str, email: str, hash_: str, user_id: str) -> str:
    if "enablePasswordDB: false" not in config:
        raise SystemExit("unexpected Dex config: 'enablePasswordDB: false' not found")
    config = config.replace("enablePasswordDB: false", "enablePasswordDB: true")
    config = re.sub(r"(?ms)^connectors:\n.*?(?=^\S)", "", config)
    if not config.endswith("\n"):
        config += "\n"
    return (
        config
        + "staticPasswords:\n"
        + f"  - email: {email}\n"
        + f"    hash: \"{hash_}\"\n"
        + "    username: ci-user\n"
        + f"    userID: {user_id}\n"
    )


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", required=True)
    ap.add_argument("--github-env", default=os.environ.get("GITHUB_ENV", ""))
    args = ap.parse_args()
    if not args.github_env:
        raise SystemExit("GITHUB_ENV is required: the identity is handed to later steps through it")
    password = secrets.token_urlsafe(24)
    print(f"::add-mask::{password}")
    with open(args.config, encoding="utf-8") as fh:
        text = fh.read()
    user_id = str(uuid.uuid4())
    rendered = render(text, EMAIL, bcrypt_hash(password), user_id)
    fd = os.open(args.config, os.O_WRONLY | os.O_TRUNC)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write(rendered)
    with open(args.github_env, "a", encoding="utf-8") as fh:
        fh.write(f"E2E_USER={EMAIL}\nE2E_PASSWORD={password}\nE2E_DEX_USER_ID={user_id}\n")
    print("dex test identity created")
    return 0


if __name__ == "__main__":
    sys.exit(main())
