"""Authentication service: verifies credentials and issues access tokens."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from src.auth.models import LoginResponse
from src.auth.token_validator import TokenValidator, encode_token
from src.config import TOKEN_EXPIRY_SECONDS
from src.user.user_repository import UserRepository


class AuthenticationError(Exception):
    """Raised when login credentials are invalid."""


class AuthService:
    def __init__(
        self,
        user_repository: UserRepository | None = None,
        validator: TokenValidator | None = None,
    ) -> None:
        self._users = user_repository or UserRepository()
        self._validator = validator or TokenValidator()

    def login(self, username: str, password: str) -> LoginResponse:
        user = self._users.find_by_username(username)
        if user is None or not self._users.verify_password(username, password):
            raise AuthenticationError("Invalid username or password.")

        expires_at = datetime.now(timezone.utc) + timedelta(seconds=TOKEN_EXPIRY_SECONDS)

        # BUG: this claims dict does not include "issued_at". TokenValidator
        # now requires that claim (see token_validator.py), so the
        # self-check below raises TokenValidationError for every login.
        claims = {
            "sub": user.id,
            "exp": expires_at.isoformat(),
            "issued_at": expires_at.isoformat(),
        }
        token = encode_token(claims)

        # Defensive check: confirm the token we just issued is actually
        # valid before handing it back to the caller.
        self._validator.validate(token)

        return LoginResponse(access_token=token, expires_at=expires_at)
