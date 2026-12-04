"""Pre-flight gate: the throwaway Dex identity can log in and holds an application membership.

Runs a real browserless login against the gateway (GET /auth/login, the Dex password form, the callback) with a
cookie jar, then calls GET /v1/me with the resulting session. It exits non-zero when the login fails, when /v1/me
is not 200, or when /v1/me shows no workspace, role or permission. A missing membership is the expected failure
until the backend exposes a supported provisioning entry point (docs/operations/INTEGRATION_FINDINGS.md,
"CI identity provisioning"). There is no skip path and no environment switch that turns a failure into success.
The password is read from E2E_PASSWORD and never printed.
"""
import argparse
import http.cookiejar
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from pathlib import Path

FORM_ACTION = re.compile(r"<form[^>]*\saction=\"([^\"]*)\"", re.I)
CI_BASE = "http://localhost:8080"


class AnyScheme(http.cookiejar.DefaultCookiePolicy):
    """The stack is plain HTTP on localhost while the API marks cookies Secure. Send them anyway (CI only)."""

    def return_ok_secure(self, cookie, request):  # noqa: ARG002
        return True

    def set_ok_secure(self, cookie, request):  # noqa: ARG002
        return True


def form_action(html: str, base: str) -> str | None:
    m = FORM_ACTION.search(html)
    return urllib.parse.urljoin(base, m.group(1).replace("&amp;", "&")) if m else None


def evaluate_me(status: int, body: str) -> list[str]:
    """Findings for a /v1/me response. An empty list means the identity has a real membership."""
    if status != 200:
        return [f"GET /v1/me returned {status}, expected 200"]
    try:
        data = json.loads(body)
    except ValueError:
        return ["GET /v1/me did not return JSON"]
    out = []
    if not isinstance(data, dict):
        return ["GET /v1/me did not return an object"]
    if not (data.get("principal") or {}).get("id"):
        out.append("no principal id")
    if not data.get("workspace_id"):
        out.append("no workspace_id")
    if not data.get("roles"):
        out.append("no roles (no ACTIVE membership)")
    if not data.get("permissions"):
        out.append("no permissions (no grants)")
    return out


def callback_failure(status: int, url: str, body: str) -> str:
    """Safe description of a failed login redirect chain: HTTP status, path and the error envelope `code` only."""
    path = urllib.parse.urlsplit(url).path
    try:
        parsed = json.loads(body)
        code = parsed.get("code") if isinstance(parsed, dict) else None
    except ValueError:
        code = None
    code = code if isinstance(code, str) and re.fullmatch(r"[A-Z0-9_]{1,64}", code) else "none"
    return f"login failed: {path} returned HTTP {status}, error code {code}"


def login(
    base: str, user: str, password: str, *, local_dex: bool = False,
) -> tuple[urllib.request.OpenerDirector, http.cookiejar.CookieJar]:
    jar = http.cookiejar.CookieJar(AnyScheme())
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))
    with opener.open(f"{base}/auth/login", timeout=30) as resp:
        page = resp.read().decode("utf-8", "replace")
        action = form_action(page, resp.geturl())
    if not action:
        raise SystemExit("login failed: the identity provider did not show a password form")
    if local_dex and not action.startswith(f"{CI_BASE}/dex/"):
        raise SystemExit("login failed: the author requires the exact local Dex origin")
    data = urllib.parse.urlencode({"login": user, "password": password}).encode()
    try:
        with opener.open(urllib.request.Request(action, data=data), timeout=30) as resp:
            resp.read()
            landed = resp.geturl()
    except urllib.error.HTTPError as err:
        raise SystemExit(callback_failure(err.code, err.geturl(), err.read().decode("utf-8", "replace"))) from None
    if not landed.startswith(f"{base}/"):
        raise SystemExit("login failed: the callback did not return to the application")
    path = urllib.parse.urlsplit(landed).path
    if path.startswith("/dex"):
        raise SystemExit(f"login failed: the flow stopped on the identity provider page {path} and never reached the callback")
    if not any(c.name.endswith("rf_session") for c in jar):
        raise SystemExit("login failed: no session cookie was issued")
    return opener, jar


def login_and_me(base: str, user: str, password: str) -> tuple[int, str]:
    opener, _ = login(base, user, password)
    try:
        with opener.open(f"{base}/v1/me", timeout=30) as resp:
            return resp.status, resp.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as err:
        return err.code, ""


def example_connector_body(name: str = "CI example ledger") -> dict:
    """The api_011 request body of the disposable synthetic SQL connector (secret reference only, no secret)."""
    return {
        "name": name,
        "protocol": "SQL",
        "config": json.loads((
            Path(__file__).resolve().parents[2]
            / "backend/src/relayforge/application/provisioning/ci_sql_manifest.json"
        ).read_text(encoding="utf-8")),
        "read_secret_ref": {"provider": "file", "ref": "example_pg_reader"},
        "network_scopes": ["example-postgres:5432"],
    }


def register_example_connector(user: str, password: str) -> tuple[str, str]:
    opener, jar = login(CI_BASE, user, password, local_dex=True)
    csrf = next((c.value for c in jar if c.name == "__Host-rf_csrf"), None)
    if not csrf:
        raise SystemExit("connector registration failed: no CSRF cookie was issued")
    body = example_connector_body()
    request = urllib.request.Request(  # noqa: S310 (fixed loopback endpoint)
        f"{CI_BASE}/v1/connectors", data=json.dumps(body).encode(), headers={
            "Content-Type": "application/json",
            "Origin": CI_BASE,
            "X-CSRF-Token": csrf,
            "Idempotency-Key": str(uuid.uuid4()),
        },
    )
    try:
        with opener.open(request, timeout=30) as response:
            connector = json.load(response)
            revision = connector.get("latest_revision") if isinstance(connector, dict) else None
            if response.status != 201 or not isinstance(revision, dict) or not revision.get("id"):
                raise SystemExit("connector registration did not create a revision")
            return str(uuid.UUID(connector["id"])), str(uuid.UUID(revision["id"]))
    except urllib.error.HTTPError as err:
        raise SystemExit(f"connector registration failed: HTTP {err.code}") from None
    except (ValueError, KeyError, TypeError):
        raise SystemExit("connector registration did not return valid IDs") from None


def validate_example_connector(user: str, password: str, connector_id: str, revision_id: str) -> None:
    connector = str(uuid.UUID(connector_id))
    revision = str(uuid.UUID(revision_id))
    opener, jar = login(CI_BASE, user, password, local_dex=True)
    csrf = next((c.value for c in jar if c.name == "__Host-rf_csrf"), None)
    if not csrf:
        raise SystemExit("connector validation failed: no CSRF cookie was issued")
    path = f"{CI_BASE}/v1/connectors/{connector}"
    request = urllib.request.Request(  # noqa: S310 (fixed loopback endpoint)
        f"{path}/validate", data=json.dumps({"revision_id": revision}).encode(), headers={
            "Content-Type": "application/json",
            "Origin": CI_BASE,
            "X-CSRF-Token": csrf,
            "Idempotency-Key": str(uuid.uuid4()),
        },
    )
    with opener.open(request, timeout=10) as response:
        if response.status != 202:
            raise SystemExit("connector validation was not accepted")
        validation = str(uuid.UUID(json.load(response)["validation_id"]))
    deadline = time.monotonic() + 90
    while time.monotonic() < deadline:
        with opener.open(f"{path}/validations/{validation}", timeout=5) as response:
            report = json.load(response)
        if report.get("subject_id") != revision:
            raise SystemExit("validation report belongs to another revision")
        outcome = report.get("outcome")
        if outcome == "PASSED":
            return
        if outcome != "PENDING":
            raise SystemExit("synthetic connector validation did not pass")
        time.sleep(2)
    raise SystemExit("synthetic connector validation timed out")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base-url", default="http://localhost:8080")
    ap.add_argument("--register-example-connector", action="store_true")
    ap.add_argument("--validate-example-connector", nargs=2, metavar=("CONNECTOR", "REVISION"))
    args = ap.parse_args()
    if (args.register_example_connector or args.validate_example_connector) and args.base_url.rstrip("/") != CI_BASE:
        ap.error("example registration requires the exact local CI origin")
    user, password = os.environ.get("E2E_USER", ""), os.environ.get("E2E_PASSWORD", "")
    if not user or not password:
        print("E2E_USER and E2E_PASSWORD are required: the throwaway Dex identity was not created")
        return 2
    try:
        status, body = login_and_me(args.base_url.rstrip("/"), user, password)
    except SystemExit as err:
        print(err)
        return 2
    except (urllib.error.URLError, OSError) as err:
        print(f"login failed: {type(err).__name__}")
        return 2
    findings = evaluate_me(status, body)
    for f in findings:
        print(f"CI identity pre-flight: {f}")
    if findings:
        print("The CI identity needs a principal, an ACTIVE membership and grants in a workspace.")
        return 3
    print("CI identity pre-flight passed: login and /v1/me succeeded with a membership")
    if args.register_example_connector or args.validate_example_connector:
        author = os.environ.get("E2E_AUTHOR_USER", "")
        author_password = os.environ.get("E2E_AUTHOR_PASSWORD", "")
        if author != "ci-author@example.test" or not author_password or author == user:
            print("connector registration requires the separate CI author")
            return 2
        try:
            if args.validate_example_connector:
                validate_example_connector(author, author_password, *args.validate_example_connector)
                print("CI SQL connector validation passed")
                return 0
            connector_id, revision_id = register_example_connector(author, author_password)
        except SystemExit as err:
            print(err)
            return 2
        except (urllib.error.URLError, OSError, ValueError, KeyError, TypeError) as err:
            print(f"CI connector operation failed: {type(err).__name__}")
            return 2
        if output := os.environ.get("GITHUB_OUTPUT"):
            with open(output, "a", encoding="utf-8") as stream:
                stream.write(f"connector_id={connector_id}\nconnector_revision_id={revision_id}\n")
        print("CI SQL connector revision registered through the authenticated API")
    return 0


if __name__ == "__main__":
    sys.exit(main())
