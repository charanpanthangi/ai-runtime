"""Integration test for the login flow.

Currently FAILING: AuthService issues tokens without the `issued_at` claim
that TokenValidator now requires, so login raises TokenValidationError
instead of returning a LoginResponse.
"""

from __future__ import annotations

from src.auth.auth_service import AuthService
from src.auth.login_controller import LoginController
from src.auth.models import LoginRequest
from src.user.user_repository import UserRepository


def test_login_with_valid_credentials_returns_access_token() -> None:
    controller = LoginController(AuthService(user_repository=UserRepository()))

    response = controller.login(LoginRequest(username="alice", password="wonderland123"))

    assert response.access_token
    assert response.token_type == "bearer"
