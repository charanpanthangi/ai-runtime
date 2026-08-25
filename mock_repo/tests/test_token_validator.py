"""Unit test for TokenValidator.

Currently FAILING for the same root cause as test_login.py: tokens minted
by AuthService are missing the issued_at claim that TokenValidator
requires, so this fails before a token can even be returned to validate.
"""

from __future__ import annotations

from src.auth.auth_service import AuthService
from src.auth.token_validator import TokenValidator
from src.user.user_repository import UserRepository


def test_validate_accepts_a_freshly_issued_token() -> None:
    users = UserRepository()
    service = AuthService(user_repository=users, validator=TokenValidator())

    response = service.login("alice", "wonderland123")

    payload = TokenValidator().validate(response.access_token)
    assert payload.sub == users.find_by_username("alice").id
