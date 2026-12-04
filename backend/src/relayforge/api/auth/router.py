"""Auth routes and request dependencies.

Browser calls authenticate with the server-side session cookie. Mutations by cookie also need the CSRF header
and a same-origin Origin or Referer. Bearer calls carry a verified ID token, are exempt from CSRF (SEC-04) and
select a workspace only among their memberships. Tokens are read from the Authorization header only,
never from a URL.
"""
import hmac
import logging
from collections.abc import Callable
from typing import Annotated, Any
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, Query, Request, Response
from fastapi.responses import RedirectResponse

from relayforge.api.auth import login_state
from relayforge.api.auth.errors import request_id
from relayforge.api.common import decode_cursor, encode_cursor, errors
from relayforge.api.problem import ApiError
from relayforge.api.schemas import Me, Page, SwitchWorkspaceRequest, Workspace
from relayforge.infrastructure.identity.config import IdentitySettings
from relayforge.infrastructure.identity.errors import AuthError, AuthInvalid, AuthRequired, CsrfFailed
from relayforge.infrastructure.identity.jwks import JwksTokenVerifier
from relayforge.infrastructure.identity.oidc import build_login_request, exchange_code
from relayforge.infrastructure.identity.sessions import AuthenticatedIdentity, IssuedSession, SessionService

LOGGER = logging.getLogger(__name__)
SESSION_COOKIE = "__Host-rf_session"
CSRF_COOKIE = "__Host-rf_csrf"
LOGIN_COOKIE = "__Host-rf_login"
CSRF_HEADER = "X-CSRF-Token"
WORKSPACE_HEADER = "X-Workspace"
SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})
NO_STORE = {"Cache-Control": "no-store"}


class Authenticator:
    def __init__(
        self,
        settings: IdentitySettings,
        sessions: SessionService,
        verifier: JwksTokenVerifier,
        code_exchange: Callable[[IdentitySettings, str, str], str] = exchange_code,
    ) -> None:
        self.settings = settings
        self.sessions = sessions
        self.verifier = verifier
        self._exchange = code_exchange

    def _check_origin(self, request: Request) -> None:
        origin = request.headers.get("origin")
        if origin is None:
            referer = request.headers.get("referer")
            if referer:
                parts = urlsplit(referer)
                origin = f"{parts.scheme}://{parts.netloc}" if parts.scheme and parts.netloc else None
        if origin is None or origin.rstrip("/") not in self.settings.allowed_origins:
            raise CsrfFailed()

    def authenticate(self, request: Request) -> AuthenticatedIdentity:
        header = request.headers.get("authorization")
        if header is not None:
            scheme, _, token = header.partition(" ")
            if scheme.lower() != "bearer" or not token.strip():
                raise AuthInvalid("The Authorization header is not a bearer token.")
            claims = self.verifier.verify(token.strip())
            workspace = self.sessions.select_workspace(
                claims.issuer, claims.subject, request.headers.get(WORKSPACE_HEADER)
            )
            return self.sessions.identity_for_workspace(workspace)
        cookie = request.cookies.get(SESSION_COOKIE)
        if not cookie:
            raise AuthRequired()
        identity, csrf_hash = self.sessions.authenticate(cookie)
        if request.method not in SAFE_METHODS:
            self._check_origin(request)
            self.sessions.check_csrf(csrf_hash, request.headers.get(CSRF_HEADER))
        return identity

    def set_cookies(self, response: Response, issued: IssuedSession) -> None:
        max_age = self.settings.session_absolute_seconds
        response.set_cookie(SESSION_COOKIE, issued.cookie_value, max_age=max_age, path="/", secure=True,
                            httponly=True, samesite="lax")
        # The CSRF token must be readable by the console to echo it in a header. It grants nothing alone.
        response.set_cookie(CSRF_COOKIE, issued.csrf_token, max_age=max_age, path="/", secure=True,
                            httponly=False, samesite="strict")

    @staticmethod
    def clear_cookies(response: Response) -> None:
        response.delete_cookie(SESSION_COOKIE, path="/", secure=True, httponly=True, samesite="lax")
        response.delete_cookie(CSRF_COOKIE, path="/", secure=True, httponly=False, samesite="strict")


def build_router(auth: Authenticator, *, release_profile: str = "standard") -> APIRouter:
    router = APIRouter()

    def current(request: Request) -> AuthenticatedIdentity:
        return auth.authenticate(request)

    Identity = Annotated[AuthenticatedIdentity, Depends(current)]  # noqa: N806

    @router.get("/auth/login")
    def login() -> RedirectResponse:
        req = build_login_request(auth.settings)
        response = RedirectResponse(req.url, status_code=302, headers=NO_STORE)
        response.set_cookie(
            LOGIN_COOKIE,
            login_state.seal(auth.settings.signing_key, req.state, req.nonce, req.code_verifier),
            max_age=login_state.MAX_AGE_SECONDS, path="/", secure=True, httponly=True, samesite="lax",
        )
        return response

    @router.get("/auth/callback")
    def callback(
        request: Request,
        code: Annotated[str, Query(max_length=2048)],
        state: Annotated[str, Query(max_length=256)],
        workspace: Annotated[str | None, Query(max_length=63)] = None,
    ) -> RedirectResponse:
        try:
            expected_state, nonce, verifier = login_state.unseal(
                auth.settings.signing_key, request.cookies.get(LOGIN_COOKIE)
            )
            if not hmac.compare_digest(state, expected_state):
                raise AuthInvalid("The login state does not match.")
            claims = auth.verifier.verify(auth._exchange(auth.settings, code, verifier), expected_nonce=nonce)
            chosen = auth.sessions.select_workspace(claims.issuer, claims.subject, workspace)
        except AuthError as exc:
            # Only the typed code and the request ID. Never the code, state, token, subject or email.
            LOGGER.warning("login callback failed code=%s request_id=%s", exc.code, request_id(request))
            raise
        # A fresh session per login, and any previous cookie of this browser is revoked (session fixation).
        auth.sessions.revoke(request.cookies.get(SESSION_COOKIE))
        issued = auth.sessions.create(chosen)
        response = RedirectResponse("/", status_code=303, headers=NO_STORE)
        response.delete_cookie(LOGIN_COOKIE, path="/", secure=True, httponly=True, samesite="lax")
        auth.set_cookies(response, issued)
        return response

    def me_of(identity: AuthenticatedIdentity) -> dict[str, Any]:
        return {
            "principal": auth.sessions.principal_ref(identity),
            "workspace_id": str(identity.tenant_id),
            "roles": list(identity.roles),
            "permissions": list(auth.sessions.permissions(identity)),
            "release_profile": release_profile,
        }

    @router.post(
        "/auth/logout",
        status_code=204,
        operation_id="api_007",
        summary="POST /auth/logout",
        responses=errors(401, 403, 404, 429, 500, 503),
    )
    def logout(request: Request, _identity: Identity) -> Response:
        auth.sessions.revoke(request.cookies.get(SESSION_COOKIE))
        response = Response(status_code=204, headers=NO_STORE)
        auth.clear_cookies(response)
        return response

    @router.post("/auth/session/rotate", status_code=204)
    def rotate(request: Request, _identity: Identity) -> Response:
        issued = auth.sessions.rotate(request.cookies.get(SESSION_COOKIE))
        response = Response(status_code=204, headers=NO_STORE)
        auth.set_cookies(response, issued)
        return response

    @router.get(
        "/v1/me",
        operation_id="api_004",
        summary="GET /v1/me",
        response_model=Me,
        responses=errors(401, 403, 404, 429, 500, 503),
    )
    def me(identity: Identity) -> dict[str, Any]:
        return me_of(identity)

    @router.get(
        "/v1/workspaces",
        operation_id="api_005",
        summary="GET /v1/workspaces",
        response_model=Page[Workspace],
        responses=errors(401, 403, 404, 429, 500, 503),
    )
    def list_workspaces(
        identity: Identity,
        limit: Annotated[int, Query(ge=1, le=200)] = 50,
        cursor: Annotated[str | None, Query(max_length=1000)] = None,
    ) -> dict[str, Any]:
        """The caller's own memberships, ordered by slug. The cursor is the last slug of the previous page."""
        after = decode_cursor(cursor) if cursor is not None else None
        if after is not None and (len(after) != 1 or not isinstance(after[0], str)):
            raise ApiError("CURSOR_INVALID", "The cursor is not valid.")
        rows = [w for w in auth.sessions.workspaces_of(identity) if after is None or w.slug > after[0]]
        page = rows[:limit]
        return {
            "items": [{"id": str(w.tenant_id), "slug": w.slug, "display_name": w.display_name} for w in page],
            "next_cursor": encode_cursor([page[-1].slug]) if len(rows) > limit else None,
        }

    @router.post(
        "/v1/session/workspace",
        operation_id="api_006",
        summary="POST /v1/session/workspace",
        response_model=Me,
        responses=errors(400, 401, 403, 404, 422, 429, 500, 503),
    )
    def switch_workspace(
        request: Request, response: Response, identity: Identity, body: SwitchWorkspaceRequest
    ) -> dict[str, Any]:
        """Cookie sessions only. The session is replaced, not edited, so the old cookie stops working."""
        if identity.session_id is None:
            raise ApiError("BAD_REQUEST", "A bearer client selects the workspace with X-Workspace.")
        issued, workspace = auth.sessions.switch_workspace(
            request.cookies.get(SESSION_COOKIE), identity, body.workspace_id, str(request.state.request_id)
        )
        auth.set_cookies(response, issued)
        response.headers["Cache-Control"] = "no-store"
        return me_of(auth.sessions.identity_for_workspace(workspace))

    return router
