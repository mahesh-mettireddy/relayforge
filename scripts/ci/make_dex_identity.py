"""Add throwaway Dex identities with random passwords to the CI Dex config.

Enables Dex password login for the operator and optional separate connector author, auditor and publisher.
Generated passwords are masked and passed to later steps through GITHUB_ENV. Dex receives bcrypt
hashes calculated in process, and the passwords stay out of process arguments and uploaded files.
"""
import argparse
import os
import re
import secrets
import sys
import uuid

EMAIL = "ci-user@example.test"
AUTHOR_EMAIL = "ci-author@example.test"
AUDITOR_EMAIL = "ci-auditor@example.test"
PUBLISHER_EMAIL = "ci-publisher@example.test"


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


def render(
    config: str, email: str, hash_: str, user_id: str, *,
    author: tuple[str, str] | None = None, auditor: tuple[str, str] | None = None,
    publisher: tuple[str, str] | None = None,
) -> str:
    if "enablePasswordDB: false" not in config:
        raise SystemExit("unexpected Dex config: 'enablePasswordDB: false' not found")
    config = config.replace("enablePasswordDB: false", "enablePasswordDB: true")
    config = re.sub(r"(?ms)^connectors:\n.*?(?=^\S)", "", config)
    if not config.endswith("\n"):
        config += "\n"
    users = [(email, hash_, user_id, "ci-user")]
    if author is not None:
        users.append((AUTHOR_EMAIL, *author, "ci-author"))
    if auditor is not None:
        users.append((AUDITOR_EMAIL, *auditor, "ci-auditor"))
    if publisher is not None:
        users.append((PUBLISHER_EMAIL, *publisher, "ci-publisher"))
    return config + "staticPasswords:\n" + "".join(
        f'  - email: {address}\n    hash: "{hashed}"\n    username: {name}\n    userID: {subject}\n'
        for address, hashed, subject, name in users
    )


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", required=True)
    ap.add_argument("--github-env", default=os.environ.get("GITHUB_ENV", ""))
    ap.add_argument("--with-connector-author", action="store_true")
    ap.add_argument("--with-auditor", action="store_true")
    ap.add_argument("--with-publisher", action="store_true")
    args = ap.parse_args()
    if not args.github_env:
        raise SystemExit("GITHUB_ENV is required: the identity is handed to later steps through it")
    password = secrets.token_urlsafe(24)
    print(f"::add-mask::{password}")
    with open(args.config, encoding="utf-8") as fh:
        text = fh.read()
    user_id = str(uuid.uuid4())
    author = None
    author_env = ""
    if args.with_connector_author:
        author_password = secrets.token_urlsafe(24)
        print(f"::add-mask::{author_password}")
        author_id = str(uuid.uuid4())
        author = (bcrypt_hash(author_password), author_id)
        author_env = (
            f"E2E_AUTHOR_USER={AUTHOR_EMAIL}\nE2E_AUTHOR_PASSWORD={author_password}\n"
            f"E2E_AUTHOR_DEX_USER_ID={author_id}\n"
        )
    auditor = None
    auditor_env = ""
    if args.with_auditor:
        auditor_password = secrets.token_urlsafe(24)
        print(f"::add-mask::{auditor_password}")
        auditor_id = str(uuid.uuid4())
        auditor = (bcrypt_hash(auditor_password), auditor_id)
        auditor_env = (
            f"E2E_AUDITOR_USER={AUDITOR_EMAIL}\nE2E_AUDITOR_PASSWORD={auditor_password}\n"
            f"E2E_AUDITOR_DEX_USER_ID={auditor_id}\n"
        )
    publisher = None
    publisher_env = ""
    if args.with_publisher:
        publisher_password = secrets.token_urlsafe(24)
        print(f"::add-mask::{publisher_password}")
        publisher_id = str(uuid.uuid4())
        publisher = (bcrypt_hash(publisher_password), publisher_id)
        publisher_env = (
            f"E2E_PUBLISHER_USER={PUBLISHER_EMAIL}\nE2E_PUBLISHER_PASSWORD={publisher_password}\n"
            f"E2E_PUBLISHER_DEX_USER_ID={publisher_id}\n"
        )
    rendered = render(text, EMAIL, bcrypt_hash(password), user_id, author=author, auditor=auditor, publisher=publisher)
    fd = os.open(args.config, os.O_WRONLY | os.O_TRUNC)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write(rendered)
    with open(args.github_env, "a", encoding="utf-8") as fh:
        fh.write(f"E2E_USER={EMAIL}\nE2E_PASSWORD={password}\nE2E_DEX_USER_ID={user_id}\n")
        fh.write(author_env)
        fh.write(auditor_env)
        fh.write(publisher_env)
    print("dex test identity created")
    return 0


if __name__ == "__main__":
    sys.exit(main())
