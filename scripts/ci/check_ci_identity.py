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
import urllib.error
import urllib.parse
import urllib.request

FORM_ACTION = re.compile(r"<form[^>]*\saction=\"([^\"]*)\"", re.I)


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


def login_and_me(base: str, user: str, password: str) -> tuple[int, str]:
    jar = http.cookiejar.CookieJar(AnyScheme())
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))
    with opener.open(f"{base}/auth/login", timeout=30) as resp:
        page = resp.read().decode("utf-8", "replace")
        action = form_action(page, resp.geturl())
    if not action:
        raise SystemExit("login failed: the identity provider did not show a password form")
    data = urllib.parse.urlencode({"login": user, "password": password}).encode()
    with opener.open(urllib.request.Request(action, data=data), timeout=30) as resp:
        resp.read()
        landed = resp.geturl()
    if not landed.startswith(base):
        raise SystemExit("login failed: the callback did not return to the application")
    if not any(c.name for c in jar):
        raise SystemExit("login failed: no session cookie was issued")
    try:
        with opener.open(f"{base}/v1/me", timeout=30) as resp:
            return resp.status, resp.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as err:
        return err.code, ""


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base-url", default="http://localhost:8080")
    args = ap.parse_args()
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
    return 0


if __name__ == "__main__":
    sys.exit(main())
