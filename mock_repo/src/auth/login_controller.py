"""Entry point for the login flow."""

from __future__ import annotations

from src.auth.auth_service import AuthenticationError, AuthService
from src.auth.models import LoginRequest, LoginResponse

__all__ = ["AuthenticationError", "LoginController"]


class LoginController:
    def __init__(self, auth_service: AuthService | None = None) -> None:
        self._auth_service = auth_service or AuthService()

    def login(self, request: LoginRequest) -> LoginResponse:
        """Handle a login request and return an access token.

        Raises AuthenticationError for bad credentials, and
        TokenValidationError (propagated from AuthService -> TokenValidator)
        if the freshly issued token fails validation.
        """
        return self._auth_service.login(request.username, request.password)
