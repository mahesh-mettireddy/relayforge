"""Authentication failures. Codes match the API_CONTRACTS error catalogue (ERR-001..ERR-005, ERR-013)."""


class AuthError(Exception):
    """A request or token failed an identity check. `code` is a catalogue code, `message` is safe."""

    status = 401
    code = "AUTH_INVALID"

    def __init__(self, message: str = "Authentication failed.") -> None:
        super().__init__(message)
        self.message = message


class AuthRequired(AuthError):
    code = "AUTH_REQUIRED"

    def __init__(self) -> None:
        super().__init__("Authentication is required.")


class AuthInvalid(AuthError):
    code = "AUTH_INVALID"


class AuthExpired(AuthError):
    code = "AUTH_EXPIRED"

    def __init__(self) -> None:
        super().__init__("The token or session has expired.")


class CsrfFailed(AuthError):
    status = 403
    code = "CSRF_FAILED"

    def __init__(self) -> None:
        super().__init__("The CSRF check failed.")


class WorkspaceNotPermitted(AuthError):
    status = 403
    code = "WORKSPACE_NOT_PERMITTED"

    def __init__(self) -> None:
        super().__init__("The caller has no membership in the requested workspace.")
